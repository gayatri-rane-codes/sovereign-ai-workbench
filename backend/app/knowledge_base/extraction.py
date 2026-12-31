"""Local, non-executing document text extractors for PDF, DOCX, TXT, MD, and CSV."""

import csv
import io
from dataclasses import dataclass

import docx
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader

from app.knowledge_base.normalization import normalize_extracted_text
from app.models.enums import DocumentFormat


class DocumentExtractionError(ValueError):
    """Sanitized failure raised when local text extraction cannot proceed safely."""

    def __init__(self, detail: str, *, error_code: str = "DOCUMENT_EXTRACTION_FAILED") -> None:
        self.detail = detail
        self.error_code = error_code
        super().__init__(detail)


@dataclass(frozen=True)
class ExtractedSection:
    """Extracted untrusted text unit preserving optional 1-indexed page provenance."""

    raw_text: str
    normalized_text: str
    page_number: int | None = None
    source_kind: str = "document"


@dataclass(frozen=True)
class ExtractedDocument:
    """Full extracted document containing ordered non-empty sections."""

    file_format: DocumentFormat
    sections: tuple[ExtractedSection, ...]
    page_count: int | None = None
    empty_page_count: int = 0


def _decode_utf8_text(raw_bytes: bytes, *, format_label: str) -> str:
    if not raw_bytes:
        raise DocumentExtractionError(
            f"{format_label} document is empty.",
            error_code="NO_EXTRACTABLE_TEXT",
        )
    if b"\x00" in raw_bytes:
        raise DocumentExtractionError(
            f"{format_label} document contains binary NUL bytes.",
            error_code="MALFORMED_DOCUMENT_CONTENT",
        )
    try:
        return raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DocumentExtractionError(
            f"{format_label} document must be valid UTF-8 text.",
            error_code="INVALID_TEXT_ENCODING",
        ) from exc


def _extract_pdf(raw_bytes: bytes) -> ExtractedDocument:
    if not raw_bytes.startswith(b"%PDF-"):
        raise DocumentExtractionError(
            "File bytes do not match a valid PDF header.",
            error_code="MALFORMED_PDF",
        )
    try:
        reader = PdfReader(io.BytesIO(raw_bytes), strict=False)
        if reader.is_encrypted:
            raise DocumentExtractionError(
                "Encrypted PDF documents are not supported for automated local extraction.",
                error_code="ENCRYPTED_PDF_UNSUPPORTED",
            )
        total_pages = len(reader.pages)
        if total_pages < 1:
            raise DocumentExtractionError(
                "PDF document contains no pages.",
                error_code="NO_EXTRACTABLE_TEXT",
            )
    except DocumentExtractionError:
        raise
    except Exception as exc:
        raise DocumentExtractionError(
            "Failed to parse uploaded PDF document safely.",
            error_code="MALFORMED_PDF",
        ) from exc

    sections: list[ExtractedSection] = []
    empty_pages = 0

    for page_num, page in enumerate(reader.pages, start=1):
        try:
            raw_page_text = page.extract_text() or ""
        except Exception as exc:
            raise DocumentExtractionError(
                f"Failed to extract text safely from PDF page {page_num}.",
                error_code="MALFORMED_PDF",
            ) from exc

        normalized = normalize_extracted_text(raw_page_text)
        if not normalized:
            empty_pages += 1
            continue

        sections.append(
            ExtractedSection(
                raw_text=raw_page_text,
                normalized_text=normalized,
                page_number=page_num,
                source_kind="pdf_page",
            )
        )

    if not sections:
        raise DocumentExtractionError(
            "PDF document contains no extractable text (OCR for scanned PDFs is not active).",
            error_code="NO_EXTRACTABLE_TEXT",
        )

    return ExtractedDocument(
        file_format=DocumentFormat.PDF,
        sections=tuple(sections),
        page_count=total_pages,
        empty_page_count=empty_pages,
    )


def _extract_docx(raw_bytes: bytes) -> ExtractedDocument:
    if not raw_bytes.startswith(b"PK\x03\x04"):
        raise DocumentExtractionError(
            "File bytes do not match a valid DOCX archive.",
            error_code="MALFORMED_DOCX",
        )
    try:
        document = docx.Document(io.BytesIO(raw_bytes))
        blocks: list[str] = []
        body_parent = document._body

        for child in document.element.body.iterchildren():
            local_tag = child.tag.rsplit("}", 1)[-1]
            if local_tag == "p":
                para_text = Paragraph(child, body_parent).text.strip()
                if para_text:
                    blocks.append(para_text)
            elif local_tag == "tbl":
                table = Table(child, body_parent)
                for row in table.rows:
                    row_cells: list[str] = []
                    prev_tc = None
                    for cell in row.cells:
                        if cell._tc is prev_tc:
                            continue
                        prev_tc = cell._tc
                        cell_val = " ".join(cell.text.split()).strip()
                        row_cells.append(cell_val)
                    if any(row_cells):
                        blocks.append(" | ".join(row_cells))
    except DocumentExtractionError:
        raise
    except Exception as exc:
        raise DocumentExtractionError(
            "Failed to parse uploaded DOCX archive safely.",
            error_code="MALFORMED_DOCX",
        ) from exc

    raw_text = "\n\n".join(blocks)
    normalized = normalize_extracted_text(raw_text)
    if not normalized:
        raise DocumentExtractionError(
            "DOCX document contains no extractable paragraph or table text.",
            error_code="NO_EXTRACTABLE_TEXT",
        )

    return ExtractedDocument(
        file_format=DocumentFormat.DOCX,
        sections=(
            ExtractedSection(
                raw_text=raw_text,
                normalized_text=normalized,
                page_number=None,
                source_kind="docx_body",
            ),
        ),
        page_count=None,
        empty_page_count=0,
    )


def _extract_plain_or_markdown(
    raw_bytes: bytes,
    *,
    file_format: DocumentFormat,
) -> ExtractedDocument:
    label = file_format.value.upper()
    raw_text = _decode_utf8_text(raw_bytes, format_label=label)
    normalized = normalize_extracted_text(raw_text)
    if not normalized:
        raise DocumentExtractionError(
            f"{label} document contains no extractable text.",
            error_code="NO_EXTRACTABLE_TEXT",
        )
    return ExtractedDocument(
        file_format=file_format,
        sections=(
            ExtractedSection(
                raw_text=raw_text,
                normalized_text=normalized,
                page_number=None,
                source_kind=file_format.value,
            ),
        ),
        page_count=None,
        empty_page_count=0,
    )


def _extract_csv(raw_bytes: bytes) -> ExtractedDocument:
    raw_text = _decode_utf8_text(raw_bytes, format_label="CSV")
    normalized_eols = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    try:
        parsed_rows = list(csv.reader(io.StringIO(normalized_eols)))
    except csv.Error as exc:
        raise DocumentExtractionError(
            "Failed to parse uploaded CSV content safely.",
            error_code="MALFORMED_CSV",
        ) from exc

    non_empty_rows = [
        [cell.strip() for cell in row] for row in parsed_rows if any(cell.strip() for cell in row)
    ]
    if not non_empty_rows:
        raise DocumentExtractionError(
            "CSV document contains no non-empty rows.",
            error_code="NO_EXTRACTABLE_TEXT",
        )

    headers = non_empty_rows[0]
    formatted_lines: list[str] = [" | ".join(headers)]
    data_rows = non_empty_rows[1:]
    has_named_headers = all(bool(h) for h in headers)

    for row in data_rows:
        if has_named_headers and len(row) == len(headers):
            pairs = [
                f"{header}: {value}" if value else f"{header}:"
                for header, value in zip(headers, row, strict=True)
            ]
            formatted_lines.append(" | ".join(pairs))
        else:
            formatted_lines.append(" | ".join(row))

    rendered = "\n".join(formatted_lines)
    normalized = normalize_extracted_text(rendered)
    if not normalized:
        raise DocumentExtractionError(
            "CSV document contains no extractable text.",
            error_code="NO_EXTRACTABLE_TEXT",
        )

    return ExtractedDocument(
        file_format=DocumentFormat.CSV,
        sections=(
            ExtractedSection(
                raw_text=raw_text,
                normalized_text=normalized,
                page_number=None,
                source_kind="csv_table",
            ),
        ),
        page_count=None,
        empty_page_count=0,
    )


def extract_document_text(
    raw_bytes: bytes,
    file_format: DocumentFormat,
) -> ExtractedDocument:
    """Dispatch local non-executing text extraction based on verified DocumentFormat."""
    if file_format == DocumentFormat.PDF:
        return _extract_pdf(raw_bytes)
    if file_format == DocumentFormat.DOCX:
        return _extract_docx(raw_bytes)
    if file_format in {DocumentFormat.TXT, DocumentFormat.MD}:
        return _extract_plain_or_markdown(raw_bytes, file_format=file_format)
    if file_format == DocumentFormat.CSV:
        return _extract_csv(raw_bytes)
    raise DocumentExtractionError(
        f"Unsupported format for local extraction: {file_format.value}.",
        error_code="UNSUPPORTED_DOCUMENT_FORMAT",
    )
