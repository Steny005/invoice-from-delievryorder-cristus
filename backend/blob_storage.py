"""File persistence for Vercel deployments; local development uses disk."""

from __future__ import annotations

from .config import IS_VERCEL


def put_bytes(pathname: str, data: bytes, content_type: str) -> str:
    if not IS_VERCEL:
        raise RuntimeError("Blob storage is only used in Vercel deployments.")
    from vercel.blob import BlobClient

    blob = BlobClient().put(
        pathname,
        data,
        access="private",
        content_type=content_type,
        add_random_suffix=False,
    )
    return blob.pathname


def get_bytes(pathname: str) -> bytes:
    if not IS_VERCEL:
        raise RuntimeError("Blob storage is only used in Vercel deployments.")
    from vercel.blob import BlobClient

    blob = BlobClient().get(pathname, access="private")
    if blob is None:
        raise FileNotFoundError(pathname)
    return b"".join(blob.stream)
