"""Safe local filesystem storage for uploaded Knowledge Base documents."""

import re
import uuid
from pathlib import Path

from app.core.config import Settings
from app.models.enums import DocumentFormat

_SAFE_STORAGE_KEY_RE = re.compile(r"^[0-9a-f-]{36}\.(?:pdf|docx|txt|md|csv)$")


class DocumentStorageError(OSError):
    """Raised when local document storage cannot safely persist or clean up a file."""


class LocalDocumentStorage:
    """Writes validated document bytes to a server-controlled directory via opaque UUID keys."""

    def __init__(self, root_dir: str | Path) -> None:
        self._root = Path(root_dir).resolve()

    @classmethod
    def from_settings(cls, settings: Settings) -> "LocalDocumentStorage":
        """Build LocalDocumentStorage rooted at configured DOCUMENT_STORAGE_PATH."""
        return cls(settings.DOCUMENT_STORAGE_PATH)

    @property
    def root_dir(self) -> Path:
        """Return resolved local storage root directory."""
        return self._root

    @staticmethod
    def build_storage_key(document_id: uuid.UUID, file_format: DocumentFormat) -> str:
        """Build opaque server-generated storage key decoupled from client filename."""
        key = f"{document_id}.{file_format.value}"
        if not _SAFE_STORAGE_KEY_RE.match(key):
            raise DocumentStorageError("Generated storage key failed safety pattern check.")
        return key

    def resolve_safe_path(self, storage_key: str) -> Path:
        """Verify storage_key strictly resolves inside configured root directory."""
        if not _SAFE_STORAGE_KEY_RE.match(storage_key):
            raise DocumentStorageError("Invalid storage key format.")
        target = (self._root / storage_key).resolve()
        if not target.is_relative_to(self._root) or target.parent != self._root:
            raise DocumentStorageError("Resolved storage path escapes configured root.")
        return target

    def save_bytes(self, *, storage_key: str, raw_bytes: bytes) -> None:
        """Safely create directory if needed and persist bytes exclusively without overwriting."""
        target = self.resolve_safe_path(storage_key)
        created = False
        try:
            self._root.mkdir(parents=True, exist_ok=True)
            with open(target, "xb") as fh:
                created = True
                fh.write(raw_bytes)
        except OSError as exc:
            if created:
                try:
                    target.unlink(missing_ok=True)
                except OSError:
                    pass
            raise DocumentStorageError("Failed to persist uploaded document locally.") from exc

    def read_bytes(self, storage_key: str) -> bytes:
        """Read validated local document bytes strictly inside the configured storage root."""
        target = self.resolve_safe_path(storage_key)
        try:
            with open(target, "rb") as fh:
                return fh.read()
        except FileNotFoundError as exc:
            raise DocumentStorageError("Stored document binary was not found locally.") from exc
        except OSError as exc:
            raise DocumentStorageError("Failed to read stored document binary locally.") from exc

    def delete_file(self, storage_key: str) -> None:
        """Best-effort cleanup of a newly written file after DB transaction failure."""
        try:
            target = self.resolve_safe_path(storage_key)
            if target.exists():
                target.unlink()
        except OSError:
            pass
