"""Strict validation for uploaded local Knowledge Base files (PDF, DOCX, TXT, MD, CSV)."""

import csv
import hashlib
import io
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

import docx
from pypdf import PdfReader
from starlette.datastructures import UploadFile

from app.models.enums import DocumentFormat

ALLOWED_MIME_BY_FORMAT: dict[DocumentFormat, frozenset[str]] = {
    DocumentFormat.PDF: frozenset({"application/pdf"}),
    DocumentFormat.DOCX: frozenset(
        {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
    ),
    DocumentFormat.TXT: frozenset({"text/plain"}),
    DocumentFormat.MD: frozenset({"text/markdown", "text/x-markdown", "text/plain"}),
    DocumentFormat.CSV: frozenset({"text/csv", "application/csv", "text/plain"}),
}

_FORBIDDEN_FILENAME_CHARS = frozenset({"\x00", "/", "\\", ":", "*", "?", '"', "<", ">", "|"})


class DocumentValidationError(ValueError):
    """Base error for rejected document uploads with mapped HTTP status and safe reason."""

    def __init__(self, detail: str, *, status_code: int, error_code: str) -> None:
        self.detail = detail
        self.status_code = status_code
        self.error_code = error_code
        super().__init__(detail)


class InvalidDocumentFilenameError(DocumentValidationError):
    """Raised when the client filename contains traversal or unsafe characters."""

    def __init__(self, detail: str = "Uploaded filename is missing or unsafe.") -> None:
        super().__init__(detail, status_code=400, error_code="INVALID_FILENAME")


class UnsupportedDocumentFormatError(DocumentValidationError):
    """Raised when extension or MIME type is not an approved Knowledge Base format."""

    def __init__(
        self,
        detail: str = "Unsupported document format or MIME type. Allowed: PDF, DOCX, TXT, MD, CSV.",
    ) -> None:
        super().__init__(detail, status_code=415, error_code="UNSUPPORTED_DOCUMENT_FORMAT")


class EmptyDocumentError(DocumentValidationError):
    """Raised when an uploaded file contains zero bytes or no content."""

    def __init__(self, detail: str = "Uploaded document file must not be empty.") -> None:
        super().__init__(detail, status_code=400, error_code="EMPTY_DOCUMENT")


class DocumentTooLargeError(DocumentValidationError):
    """Raised when uploaded file size exceeds configured MAX_UPLOAD_SIZE_MB."""

    def __init__(self, max_mb: int) -> None:
        super().__init__(
            f"Uploaded document exceeds the maximum allowed size of {max_mb} MB.",
            status_code=413,
            error_code="DOCUMENT_TOO_LARGE",
        )


class MalformedDocumentContentError(DocumentValidationError):
    """Raised when file bytes do not match a valid structure for the declared format."""

    def __init__(self, detail: str = "Uploaded file content is invalid or corrupted.") -> None:
        super().__init__(detail, status_code=400, error_code="MALFORMED_DOCUMENT_CONTENT")


@dataclass(frozen=True)
class ValidatedUploadPayload:
    """Normalized, verified binary payload ready for deduplication and atomic storage."""

    original_filename: str
    file_format: DocumentFormat
    mime_type: str
    raw_bytes: bytes
    file_size_bytes: int
    sha256_checksum: str


def validate_upload_filename(raw_filename: str | None) -> tuple[str, DocumentFormat]:
    """Reject traversal/unsafe client filenames and resolve an approved DocumentFormat."""
    if raw_filename is None or not raw_filename.strip():
        raise InvalidDocumentFilenameError("Uploaded filename is required.")

    candidate = raw_filename.strip()
    if len(candidate) > 255:
        raise InvalidDocumentFilenameError("Uploaded filename exceeds 255 characters.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in candidate):
        raise InvalidDocumentFilenameError("Uploaded filename contains invalid control characters.")
    if any(ch in _FORBIDDEN_FILENAME_CHARS for ch in candidate) or ".." in candidate:
        raise InvalidDocumentFilenameError(
            "Uploaded filename contains disallowed path or traversal characters."
        )
    if (
        PureWindowsPath(candidate).name != candidate
        or PurePosixPath(candidate).name != candidate
        or candidate.startswith(".")
        or candidate.endswith(".")
    ):
        raise InvalidDocumentFilenameError("Uploaded filename is not a safe standalone filename.")

    ext = Path(candidate).suffix.lower().lstrip(".")
    try:
        doc_format = DocumentFormat(ext)
    except ValueError as exc:
        raise UnsupportedDocumentFormatError(
            "Unsupported file extension. Allowed formats: pdf, docx, txt, md, csv."
        ) from exc

    return candidate, doc_format


def validate_mime_type(raw_mime: str | None, expected_format: DocumentFormat) -> str:
    """Validate declared Content-Type against strict allowlisted MIMEs for the format."""
    if raw_mime is None or not raw_mime.strip():
        raise UnsupportedDocumentFormatError("Document Content-Type MIME header is required.")
    normalized = raw_mime.split(";", 1)[0].strip().lower()
    allowed = ALLOWED_MIME_BY_FORMAT[expected_format]
    if normalized not in allowed:
        raise UnsupportedDocumentFormatError(
            f"MIME type '{normalized}' does not match expected format '{expected_format.value}'."
        )
    return normalized


async def read_bounded_upload(upload: UploadFile, *, max_bytes: int) -> bytes:
    """Read upload stream safely with hard size cap to prevent memory exhaustion."""
    chunks: list[bytes] = []
    total_read = 0
    chunk_size = 64 * 1024

    while True:
        chunk = await upload.read(chunk_size)
        if not chunk:
            break
        total_read += len(chunk)
        if total_read > max_bytes:
            raise DocumentTooLargeError(max_mb=max(1, max_bytes // (1024 * 1024)))
        chunks.append(chunk)

    raw_bytes = b"".join(chunks)
    if not raw_bytes:
        raise EmptyDocumentError()
    return raw_bytes


def validate_file_content(raw_bytes: bytes, file_format: DocumentFormat) -> None:
    """Verify file magic bytes and structural integrity without full RAG indexing."""
    if not raw_bytes:
        raise EmptyDocumentError()

    if file_format == DocumentFormat.PDF:
        if not raw_bytes.startswith(b"%PDF-"):
            raise MalformedDocumentContentError("File signature does not match a valid PDF.")
        try:
            reader = PdfReader(io.BytesIO(raw_bytes), strict=False)
            if len(reader.pages) < 1:
                raise MalformedDocumentContentError("PDF document contains no pages.")
        except MalformedDocumentContentError:
            raise
        except Exception as exc:
            raise MalformedDocumentContentError("Uploaded PDF structure is malformed.") from exc
        return

    if file_format == DocumentFormat.DOCX:
        if not raw_bytes.startswith(b"PK\x03\x04"):
            raise MalformedDocumentContentError(
                "File signature does not match a valid DOCX archive."
            )
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                names = set(zf.namelist())
                if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                    raise MalformedDocumentContentError("Archive is missing required DOCX entries.")
            docx.Document(io.BytesIO(raw_bytes))
        except MalformedDocumentContentError:
            raise
        except Exception as exc:
            raise MalformedDocumentContentError("Uploaded DOCX archive is malformed.") from exc
        return

    if b"\x00" in raw_bytes:
        raise MalformedDocumentContentError(
            "Text-based documents must not contain binary NUL bytes."
        )

    try:
        decoded = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MalformedDocumentContentError(
            f"Uploaded {file_format.value.upper()} file must be valid UTF-8 text."
        ) from exc

    if not decoded.strip():
        raise EmptyDocumentError("Uploaded document contains only whitespace.")

    if file_format == DocumentFormat.CSV:
        try:
            rows = list(csv.reader(io.StringIO(decoded)))
        except csv.Error as exc:
            raise MalformedDocumentContentError("Uploaded CSV structure is malformed.") from exc
        if not any(any(cell.strip() for cell in row) for row in rows):
            raise MalformedDocumentContentError("Uploaded CSV contains no non-empty rows.")


def compute_sha256_hex(raw_bytes: bytes) -> str:
    """Return lowercase 64-character SHA-256 hex digest for deduplication."""
    return hashlib.sha256(raw_bytes).hexdigest()


async def validate_uploaded_document(
    upload: UploadFile,
    *,
    max_upload_size_mb: int,
) -> ValidatedUploadPayload:
    """Run complete filename, MIME, bounded-size, content, and SHA-256 checks."""
    original_filename, doc_format = validate_upload_filename(upload.filename)
    mime_type = validate_mime_type(upload.content_type, doc_format)
    max_bytes = max(1, int(max_upload_size_mb)) * 1024 * 1024
    raw_bytes = await read_bounded_upload(upload, max_bytes=max_bytes)
    validate_file_content(raw_bytes, doc_format)
    checksum = compute_sha256_hex(raw_bytes)
    return ValidatedUploadPayload(
        original_filename=original_filename,
        file_format=doc_format,
        mime_type=mime_type,
        raw_bytes=raw_bytes,
        file_size_bytes=len(raw_bytes),
        sha256_checksum=checksum,
    )
