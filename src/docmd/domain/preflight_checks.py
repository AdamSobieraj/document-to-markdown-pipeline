"""Pure helpers for pre-flight file integrity checks (no I/O, no infra)."""

DEFAULT_FORMAT_CHECKS = "pdf=.pdf;zip=.docx,.xlsx,.pptx;text=.md,.txt,.xml,.xsd,.json"


def parse_hex_bytes(raw: str) -> bytes:
    """Convert a hex string like ``504b0304`` to bytes."""
    return bytes.fromhex(raw)


def parse_format_checks(raw: str) -> dict[str, str]:
    """Parse a ``FORMAT_CHECKS`` string into an extension -> check-type map.

    Format: ``type=ext1,ext2;type2=ext3,ext4``
    Example: ``pdf=.pdf;zip=.docx,.xlsx,.pptx;text=.md,.txt,.xml``
    """
    result: dict[str, str] = {}
    for part in raw.split(";"):
        part = part.strip()
        if "=" not in part:
            continue
        fmt_type, exts = part.split("=", 1)
        fmt_type = fmt_type.strip()
        for ext in exts.split(","):
            ext = ext.strip().lower()
            if ext:
                result[ext] = fmt_type
    return result
