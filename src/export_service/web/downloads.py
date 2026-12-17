"""File downloads: a Content-Disposition that keeps non-ASCII names (RFC 6266 / RFC 5987)."""

from urllib.parse import quote


def attachment(filename: str) -> str:
    fallback = "".join(ch if ch.isascii() and (ch.isalnum() or ch in " ._-()") else "_" for ch in filename)
    return f"attachment; filename=\"{fallback or 'download'}\"; filename*=UTF-8''{quote(filename, safe='')}"
