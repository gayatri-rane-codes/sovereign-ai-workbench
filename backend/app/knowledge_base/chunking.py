"""Configurable boundary-aware document chunking preserving page and metadata provenance."""

from dataclasses import dataclass
from typing import Any

from app.knowledge_base.extraction import ExtractedDocument, ExtractedSection
from app.models.knowledge_base import Document


class DocumentChunkingError(ValueError):
    """Raised when chunking configuration or extracted text produces invalid chunks."""

    def __init__(self, detail: str, *, error_code: str = "DOCUMENT_CHUNKING_FAILED") -> None:
        self.detail = detail
        self.error_code = error_code
        super().__init__(detail)


@dataclass(frozen=True)
class ChunkedDocumentSegment:
    """Normalized document chunk ready for local embedding and PostgreSQL pgvector persistence."""

    chunk_index: int
    chunk_text: str
    page_number: int | None
    machine_id: str
    machine_type: str
    department: str
    version: str
    access_level: str
    metadata_json: dict[str, Any]


_SEPARATORS: tuple[str, ...] = ("\n\n", "\n", ". ", "; ", " | ", " ")


def _split_oversized_span(text: str, *, max_len: int, sep_index: int = 0) -> list[str]:
    """Recursively split a text block into units <= max_len at natural technical boundaries."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_len:
        return [cleaned]
    if sep_index >= len(_SEPARATORS):
        return [cleaned[i : i + max_len].strip() for i in range(0, len(cleaned), max_len)]

    sep = _SEPARATORS[sep_index]
    if sep not in cleaned:
        return _split_oversized_span(cleaned, max_len=max_len, sep_index=sep_index + 1)

    parts = cleaned.split(sep)
    result: list[str] = []
    suffix = sep if sep in {". ", "; "} else ""

    for idx, raw_part in enumerate(parts):
        piece = raw_part.strip()
        if not piece:
            continue
        if suffix and idx < len(parts) - 1:
            piece = f"{piece}{suffix.rstrip()}"
        if len(piece) <= max_len:
            result.append(piece)
        else:
            result.extend(_split_oversized_span(piece, max_len=max_len, sep_index=sep_index + 1))
    return [item for item in result if item]


def _build_tail_overlap(text: str, *, overlap_chars: int) -> str:
    """Extract clean tail overlap aligned on word boundaries so tokens/numbers remain intact."""
    if overlap_chars <= 0 or len(text) <= overlap_chars:
        return text if overlap_chars > 0 else ""

    tail = text[-overlap_chars:]
    first_space = tail.find(" ")
    if first_space != -1 and first_space < len(tail) - 1:
        snapped = tail[first_space + 1 :].strip()
        if snapped:
            return snapped
    return tail.strip()


def _chunk_section(
    section: ExtractedSection,
    *,
    chunk_size: int,
    chunk_overlap: int,
) -> list[str]:
    text = section.normalized_text.strip()
    if not text:
        return []
    if len(text) <= chunk_size:
        return [text]

    units = _split_oversized_span(text, max_len=chunk_size)
    if not units:
        return []

    chunks: list[str] = []
    current_parts: list[str] = []
    current_len = 0

    for unit in units:
        separator_len = 2 if current_parts and ("\n" in unit or len(unit) > 80) else 1
        candidate_len = current_len + (separator_len if current_parts else 0) + len(unit)

        if current_parts and candidate_len > chunk_size:
            emitted = "\n".join(current_parts).strip()
            if emitted:
                chunks.append(emitted)

            overlap_prefix = _build_tail_overlap(emitted, overlap_chars=chunk_overlap)
            # Ensure overlap leaves room for the incoming unit so progress is guaranteed.
            if overlap_prefix and len(overlap_prefix) + 1 + len(unit) <= chunk_size:
                current_parts = [overlap_prefix, unit]
                current_len = len(overlap_prefix) + 1 + len(unit)
            else:
                current_parts = [unit]
                current_len = len(unit)
        else:
            current_parts.append(unit)
            current_len = candidate_len

    if current_parts:
        emitted = "\n".join(current_parts).strip()
        if emitted:
            chunks.append(emitted)

    return chunks


def chunk_extracted_document(
    extracted: ExtractedDocument,
    *,
    document: Document,
    chunk_size: int,
    chunk_overlap: int,
) -> list[ChunkedDocumentSegment]:
    """Split an ExtractedDocument into ordered chunks preserving page and metadata provenance."""
    if chunk_size < 1:
        raise DocumentChunkingError(
            "Chunk size must be positive.", error_code="INVALID_CHUNK_CONFIG"
        )
    if chunk_overlap < 0 or chunk_overlap >= chunk_size:
        raise DocumentChunkingError(
            "Chunk overlap must be non-negative and strictly less than chunk size.",
            error_code="INVALID_CHUNK_CONFIG",
        )

    segments: list[ChunkedDocumentSegment] = []
    next_index = 0

    for section in extracted.sections:
        raw_len = len(section.raw_text)
        section_chunks = _chunk_section(
            section,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
        for chunk_text in section_chunks:
            cleaned = chunk_text.strip()
            if not cleaned:
                continue
            segments.append(
                ChunkedDocumentSegment(
                    chunk_index=next_index,
                    chunk_text=cleaned,
                    page_number=section.page_number,
                    machine_id=document.machine_id,
                    machine_type=document.machine_type,
                    department=document.department,
                    version=document.version,
                    access_level=document.access_level,
                    metadata_json={
                        "original_filename": document.original_filename,
                        "file_format": document.file_format,
                        "page_number": section.page_number,
                        "source_kind": section.source_kind,
                        "char_length": len(cleaned),
                        "section_raw_char_length": raw_len,
                        "normalized": True,
                    },
                )
            )
            next_index += 1

    if not segments:
        raise DocumentChunkingError(
            "Document chunking produced zero non-empty text chunks.",
            error_code="EMPTY_CHUNKS",
        )

    return segments
