"""Small pure helpers shared by the local modules (no I/O, no imports from this package)."""


def is_blank(value: str | None) -> bool:
    """True for "" or whitespace only; None is "not given", not blank."""
    return value is not None and not value.strip()
