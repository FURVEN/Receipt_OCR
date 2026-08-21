DOCUMENT_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".pdf": (b"%PDF-",),
}


def has_valid_document_signature(extension: str, data: bytes) -> bool:
    signatures = DOCUMENT_SIGNATURES.get(extension)
    if signatures is None:
        return extension == ".txt"
    return any(data.startswith(signature) for signature in signatures)
