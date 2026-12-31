"""Safe, engineering-preserving text cleaning and normalization for RAG ingestion."""

import re
import unicodedata

# Strip invisible zero-width formatting characters without altering technical punctuation.
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff\u2060]")
# Collapse multiple horizontal whitespace characters while keeping newlines intact.
_HORIZONTAL_SPACE_RE = re.compile(r"[ \t\f\v]+")
# Collapse three or more consecutive newlines down to one paragraph separator.
_EXCESS_NEWLINES_RE = re.compile(r"\n{3,}")


def normalize_extracted_text(raw_text: str) -> str:
    """Clean noisy extraction whitespace while preserving headings, tables, units, and IDs.

    Never summarizes, rewrites, executes, or strips numeric values, units, or table pipes.
    """
    if not raw_text:
        return ""

    text = unicodedata.normalize("NFC", raw_text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _ZERO_WIDTH_RE.sub("", text)

    cleaned_chars: list[str] = []
    for ch in text:
        if ch in {"\n", "\t"} or (ord(ch) >= 32 and ord(ch) != 127):
            cleaned_chars.append(ch)
    text = "".join(cleaned_chars)

    normalized_lines: list[str] = []
    for line in text.split("\n"):
        collapsed = _HORIZONTAL_SPACE_RE.sub(" ", line).strip()
        normalized_lines.append(collapsed)

    joined = "\n".join(normalized_lines)
    joined = _EXCESS_NEWLINES_RE.sub("\n\n", joined)
    return joined.strip()
