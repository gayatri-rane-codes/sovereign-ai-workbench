"""Unit tests for Day 16 local extraction, normalization, chunking, and Ollama embeddings."""

import io
import math
import uuid
from datetime import UTC, datetime

import docx
import httpx
import pytest
from pydantic import ValidationError
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.ai import (
    AITaskType,
    EmbeddingProvider,
    EmbeddingRequest,
    EmbeddingResponse,
    ModelRoute,
    ModelRouter,
    OllamaProvider,
    ProviderHealthStatus,
    ProviderTimeoutError,
)
from app.core.config import Settings
from app.knowledge_base import (
    DocumentChunkingError,
    DocumentEmbeddingError,
    DocumentExtractionError,
    ExtractedDocument,
    ExtractedSection,
    chunk_extracted_document,
    extract_document_text,
    generate_validated_chunk_embeddings,
    normalize_extracted_text,
    validate_embedding_vector,
)
from app.models.enums import DocumentFormat, DocumentStatus
from app.models.knowledge_base import EMBEDDING_DIMENSION, Document


def _make_text_pdf_bytes(
    pages: list[str | None],
    *,
    encrypt_password: str | None = None,
) -> bytes:
    """Create a real multi-page PDF with extractable text streams (and optional blank/encrypted)."""
    writer = PdfWriter()
    font_dict = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    font_ref = writer._add_object(font_dict)

    for page_text in pages:
        page = writer.add_blank_page(width=612, height=792)
        if page_text:
            safe_ascii = page_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            page[NameObject("/Resources")] = DictionaryObject(
                {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
            )
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 72 720 Td ({safe_ascii}) Tj ET".encode("latin-1"))
            page[NameObject("/Contents")] = writer._add_object(stream)

    if encrypt_password is not None:
        writer.encrypt(encrypt_password)

    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_dummy_document(*, file_format: str = "pdf", filename: str = "manual.pdf") -> Document:
    now = datetime.now(tz=UTC)
    return Document(
        id=uuid.uuid4(),
        original_filename=filename,
        storage_key=f"{uuid.uuid4()}.{file_format}",
        file_format=file_format,
        mime_type="application/pdf",
        file_size_bytes=512,
        sha256_checksum="a" * 64,
        asset_id=uuid.uuid4(),
        machine_id="CNC-001",
        machine_type="CNC Milling Machine",
        department="Machining",
        version="2.0",
        access_level="CONFIDENTIAL",
        uploaded_by_user_id=uuid.uuid4(),
        status=DocumentStatus.UPLOADED.value,
        chunk_count=0,
        created_at=now,
        updated_at=now,
    )


def test_extract_pdf_multipage_blank_page_malformed_and_encrypted() -> None:
    """PDF extraction preserves page numbers, skips blank pages, and blocks bad/encrypted PDFs."""
    pdf_bytes = _make_text_pdf_bytes(
        [
            "CNC-001 Page One: Spindle oil temp threshold 88.4 C.",
            None,
            "CNC-001 Page Three: Check axial play tolerance -0.02 mm.",
        ]
    )
    extracted = extract_document_text(pdf_bytes, DocumentFormat.PDF)
    assert extracted.page_count == 3
    assert extracted.empty_page_count == 1
    assert len(extracted.sections) == 2
    assert extracted.sections[0].page_number == 1
    assert "88.4 C" in extracted.sections[0].normalized_text
    assert extracted.sections[1].page_number == 3
    assert "-0.02 mm" in extracted.sections[1].normalized_text

    # All-blank PDF (scanned image placeholder) fails cleanly without faking OCR
    blank_pdf = _make_text_pdf_bytes([None, None])
    with pytest.raises(DocumentExtractionError) as exc_blank:
        extract_document_text(blank_pdf, DocumentFormat.PDF)
    assert exc_blank.value.error_code == "NO_EXTRACTABLE_TEXT"
    assert "OCR" in exc_blank.value.detail

    # Encrypted PDF rejected safely
    encrypted_pdf = _make_text_pdf_bytes(["Secret"], encrypt_password="plant-secret")
    with pytest.raises(DocumentExtractionError) as exc_enc:
        extract_document_text(encrypted_pdf, DocumentFormat.PDF)
    assert exc_enc.value.error_code == "ENCRYPTED_PDF_UNSUPPORTED"

    # Malformed PDF rejected safely
    with pytest.raises(DocumentExtractionError) as exc_bad:
        extract_document_text(b"%PDF-1.4\n%%corrupted-xref", DocumentFormat.PDF)
    assert exc_bad.value.error_code == "MALFORMED_PDF"


def test_extract_docx_paragraphs_tables_order_and_empty() -> None:
    """DOCX extraction preserves reading order across paragraphs and tables cleanly."""
    doc = docx.Document()
    doc.add_paragraph("Section 1: CNC-002 Bearing Limits")
    table = doc.add_table(rows=2, cols=3)
    table.cell(0, 0).text = "Sensor"
    table.cell(0, 1).text = "Warning"
    table.cell(0, 2).text = "Critical"
    table.cell(1, 0).text = "vibration"
    table.cell(1, 1).text = "5.5 mm/s"
    table.cell(1, 2).text = "8.5 mm/s"
    doc.add_paragraph("Section 2: Torque locknut to 45 Nm.")
    buf = io.BytesIO()
    doc.save(buf)

    extracted = extract_document_text(buf.getvalue(), DocumentFormat.DOCX)
    assert len(extracted.sections) == 1
    assert extracted.sections[0].page_number is None
    text = extracted.sections[0].normalized_text
    assert text.index("Section 1") < text.index("Sensor | Warning | Critical")
    assert text.index("vibration | 5.5 mm/s | 8.5 mm/s") < text.index("Section 2")

    empty_doc = docx.Document()
    empty_buf = io.BytesIO()
    empty_doc.save(empty_buf)
    with pytest.raises(DocumentExtractionError) as exc_empty:
        extract_document_text(empty_buf.getvalue(), DocumentFormat.DOCX)
    assert exc_empty.value.error_code == "NO_EXTRACTABLE_TEXT"


def test_extract_txt_bom_invalid_utf8_markdown_and_csv() -> None:
    """TXT, BOM TXT, MD, quoted CSV, malformed CSV, and bad UTF-8 extract cleanly."""
    # UTF-8 BOM TXT
    bom_txt = b"\xef\xbb\xbfPRESS-001 Hydraulic Line Pressure\r\nNominal: 180.0 bar\r\n"
    txt_res = extract_document_text(bom_txt, DocumentFormat.TXT)
    assert "PRESS-001" in txt_res.sections[0].normalized_text
    assert "\ufeff" not in txt_res.sections[0].normalized_text
    assert "180.0 bar" in txt_res.sections[0].normalized_text

    # Invalid UTF-8
    with pytest.raises(DocumentExtractionError) as exc_utf8:
        extract_document_text(b"\xff\xfe\x80", DocumentFormat.TXT)
    assert exc_utf8.value.error_code == "INVALID_TEXT_ENCODING"

    # Markdown headings preserved
    md_bytes = b"# MOTOR-001 Thermal Manual\n\n## Bearing Limits\n- Max: 95.0 C\n"
    md_res = extract_document_text(md_bytes, DocumentFormat.MD)
    assert "# MOTOR-001 Thermal Manual" in md_res.sections[0].normalized_text
    assert "## Bearing Limits" in md_res.sections[0].normalized_text

    # CSV headers + quoted fields
    csv_bytes = (
        b'asset,sensor,note\r\nCNC-001,temperature,"High load threshold, check coolant flow"\r\n'
    )
    csv_res = extract_document_text(csv_bytes, DocumentFormat.CSV)
    csv_norm = csv_res.sections[0].normalized_text
    assert "asset | sensor | note" in csv_norm
    assert (
        "asset: CNC-001 | sensor: temperature | note: High load threshold, check coolant flow"
        in csv_norm
    )

    # Empty CSV
    with pytest.raises(DocumentExtractionError) as exc_csv:
        extract_document_text(b" , \n , ", DocumentFormat.CSV)
    assert exc_csv.value.error_code == "NO_EXTRACTABLE_TEXT"


def test_normalization_preserves_technical_units_and_keeps_raw_distinction() -> None:
    """Whitespace/zero-width normalization leaves numeric readings, units, and IDs intact."""
    raw = (
        "CNC-001\u200b  Spindle   Temp:  -12.50 °C   "
        "\r\n\r\n\r\n\r\nVibration: 4.20  mm/s | 1800 RPM"
    )
    cleaned = normalize_extracted_text(raw)
    assert cleaned != raw
    assert "CNC-001 Spindle Temp: -12.50 °C" in cleaned
    assert "Vibration: 4.20 mm/s | 1800 RPM" in cleaned
    assert "\n\n\n" not in cleaned


def test_chunking_config_bounds_overlap_order_pages_and_metadata() -> None:
    """Chunker preserves ordering, pages, metadata, overlap, and config constraints cleanly."""
    with pytest.raises(ValidationError):
        Settings(RAG_CHUNK_SIZE_CHARS=400, RAG_CHUNK_OVERLAP_CHARS=400)

    doc = _make_dummy_document()
    large_p1 = " ".join(f"TokenP1_{i:03d}_CNC001" for i in range(60))
    small_p2 = "Page two critical check value 92.5 C."
    extracted = ExtractedDocument(
        file_format=DocumentFormat.PDF,
        sections=(
            ExtractedSection(raw_text=large_p1, normalized_text=large_p1, page_number=1),
            ExtractedSection(raw_text=small_p2, normalized_text=small_p2, page_number=2),
        ),
        page_count=2,
        empty_page_count=0,
    )

    chunks = chunk_extracted_document(
        extracted,
        document=doc,
        chunk_size=220,
        chunk_overlap=40,
    )
    assert len(chunks) >= 4
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    assert all(1 <= len(c.chunk_text) <= 220 for c in chunks)
    assert chunks[0].page_number == 1
    assert chunks[-1].page_number == 2
    assert all(c.machine_id == "CNC-001" for c in chunks)
    assert all(c.department == "Machining" for c in chunks)
    assert all(c.access_level == "CONFIDENTIAL" for c in chunks)
    assert all(c.metadata_json["original_filename"] == "manual.pdf" for c in chunks)

    # Overlap exists between consecutive chunks on page 1
    assert any(word in chunks[1].chunk_text for word in chunks[0].chunk_text.split()[-5:])

    with pytest.raises(DocumentChunkingError):
        chunk_extracted_document(
            ExtractedDocument(file_format=DocumentFormat.TXT, sections=()),
            document=doc,
            chunk_size=500,
            chunk_overlap=50,
        )


def test_embedding_validation_rejects_bad_dimensions_nan_inf_offline_and_missing_model() -> None:
    """Embedding validator rejects invalid vectors, NaN/Inf, offline Ollama, and missing models."""
    with pytest.raises(DocumentEmbeddingError) as exc_dim:
        validate_embedding_vector([0.1] * 512, expected_dimension=EMBEDDING_DIMENSION)
    assert exc_dim.value.error_code == "EMBEDDING_DIMENSION_MISMATCH"

    with pytest.raises(DocumentEmbeddingError) as exc_nan:
        validate_embedding_vector([float("nan")] * EMBEDDING_DIMENSION)
    assert exc_nan.value.error_code == "INVALID_EMBEDDING_VALUE"

    with pytest.raises(DocumentEmbeddingError) as exc_inf:
        validate_embedding_vector([float("inf")] * EMBEDDING_DIMENSION)
    assert exc_inf.value.error_code == "INVALID_EMBEDDING_VALUE"

    with pytest.raises(DocumentEmbeddingError) as exc_bool:
        validate_embedding_vector([True] * EMBEDDING_DIMENSION)
    assert exc_bool.value.error_code == "INVALID_EMBEDDING_VALUE"

    class _FakeEmbedProvider(EmbeddingProvider):
        provider_name = "ollama-test"

        def __init__(self, *, reachable: bool, models: list[str], mode: str = "ok") -> None:
            self._reachable = reachable
            self._models = models
            self._mode = mode
            self.calls: list[list[str]] = []

        async def health_check(self) -> ProviderHealthStatus:
            return ProviderHealthStatus(
                provider=self.provider_name,
                reachable=self._reachable,
                installed_models=self._models,
                detail="ok" if self._reachable else "unreachable",
            )

        async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
            self.calls.append(list(request.texts))
            if self._mode == "timeout":
                raise ProviderTimeoutError("timeout", provider=self.provider_name)
            if self._mode == "bad_dim":
                return EmbeddingResponse(
                    provider=self.provider_name,
                    model=request.model or "nomic-embed-text",
                    embeddings=[[0.1] * 512 for _ in request.texts],
                    dimensions=512,
                )
            if self._mode == "nan":
                return EmbeddingResponse(
                    provider=self.provider_name,
                    model=request.model or "nomic-embed-text",
                    embeddings=[[float("nan")] * 768 for _ in request.texts],
                    dimensions=768,
                )
            return EmbeddingResponse(
                provider=self.provider_name,
                model=request.model or "nomic-embed-text",
                embeddings=[[0.01] * 768 for _ in request.texts],
                dimensions=768,
            )

    def _make_router(provider: EmbeddingProvider) -> ModelRouter:
        return ModelRouter(
            text_providers={},
            embedding_providers={provider.provider_name: provider},
            routes={
                AITaskType.EMBEDDING: ModelRoute(
                    task=AITaskType.EMBEDDING,
                    provider_name=provider.provider_name,
                    model_name="nomic-embed-text",
                    modality="embedding",
                )
            },
        )

    from tests.test_auth_api import _drive_coro

    # 1. Valid multi-batch embedding generation (5 chunks in batch_size=2 -> 3 calls)
    ok_provider = _FakeEmbedProvider(reachable=True, models=["nomic-embed-text:latest"])
    res = _drive_coro(
        generate_validated_chunk_embeddings(
            ["c1", "c2", "c3", "c4", "c5"],
            model_router=_make_router(ok_provider),
            batch_size=2,
        )
    )
    assert res.dimensions == 768
    assert len(res.vectors) == 5
    assert [len(batch) for batch in ok_provider.calls] == [2, 2, 1]

    # 2. Ollama unreachable
    off_provider = _FakeEmbedProvider(reachable=False, models=[])
    with pytest.raises(DocumentEmbeddingError) as exc_off:
        _drive_coro(
            generate_validated_chunk_embeddings(["c1"], model_router=_make_router(off_provider))
        )
    assert exc_off.value.error_code == "AI_PROVIDER_UNREACHABLE"

    # 3. Missing required model (no silent fallback)
    missing_provider = _FakeEmbedProvider(reachable=True, models=["qwen2.5:3b"])
    with pytest.raises(DocumentEmbeddingError) as exc_missing:
        _drive_coro(
            generate_validated_chunk_embeddings(["c1"], model_router=_make_router(missing_provider))
        )
    assert exc_missing.value.error_code == "AI_MODEL_NOT_FOUND"

    # 4. Timeout, wrong dims, NaN via provider
    for mode in ("timeout", "bad_dim", "nan"):
        bad_provider = _FakeEmbedProvider(
            reachable=True, models=["nomic-embed-text:latest"], mode=mode
        )
        with pytest.raises(DocumentEmbeddingError):
            _drive_coro(
                generate_validated_chunk_embeddings(["c1"], model_router=_make_router(bad_provider))
            )

    # 5. Malformed Ollama HTTP payload via MockTransport
    malformed_transport = httpx.MockTransport(
        lambda req: (
            httpx.Response(200, json={"models": [{"name": "nomic-embed-text:latest"}]})
            if req.url.path == "/api/tags"
            else httpx.Response(200, json={"embeddings": "not-a-list"})
        )
    )
    settings = Settings()
    bad_ollama = OllamaProvider.from_settings(settings, transport=malformed_transport)
    with pytest.raises(DocumentEmbeddingError):
        _drive_coro(
            generate_validated_chunk_embeddings(["c1"], model_router=_make_router(bad_ollama))
        )
    assert not math.isnan(res.vectors[0][0])
