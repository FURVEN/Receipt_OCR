import os
from abc import ABC, abstractmethod
from pathlib import Path
from uuid import uuid4

from botocore.config import Config

from app.config import Settings


def _validate_key(key: str) -> None:
    if not key or ".." in Path(key).parts or Path(key).is_absolute():
        raise ValueError("invalid storage key")


class StorageBackend(ABC):
    @abstractmethod
    def save(self, key: str, data: bytes) -> None: ...

    @abstractmethod
    def load(self, key: str) -> bytes: ...

    @abstractmethod
    def delete(self, key: str) -> None:
        """Delete idempotently; a missing object must be treated as success."""
        ...

    def check_ready(self) -> None:
        """Verify the configured private storage can be reached without user data."""



class LocalStorage(StorageBackend):
    def __init__(self, root: str | Path):
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        _validate_key(key)
        return self.root.joinpath(*Path(key).parts)

    def save(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
        try:
            with temporary.open("wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            if temporary.exists():
                temporary.unlink()

    def load(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str) -> None:
        path = self._path(key)
        if path.exists():
            path.unlink()

    def check_ready(self) -> None:
        key = f".readiness/{uuid4().hex}.probe"
        try:
            self.save(key, b"ok")
            if self.load(key) != b"ok":
                raise OSError("local storage readiness probe failed")
        finally:
            self.delete(key)


class S3Storage(StorageBackend):
    def __init__(self, settings: Settings):
        if not all((settings.s3_bucket, settings.s3_access_key_id, settings.s3_secret_access_key)):
            raise ValueError("S3 storage settings are incomplete")
        import boto3

        self.bucket = settings.s3_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key_id,
            aws_secret_access_key=settings.s3_secret_access_key,
            config=Config(
                connect_timeout=settings.s3_connect_timeout_seconds,
                read_timeout=settings.s3_read_timeout_seconds,
                retries={
                    "mode": "standard",
                    "total_max_attempts": settings.s3_retry_max_attempts,
                },
            ),
        )

    def save(self, key: str, data: bytes) -> None:
        _validate_key(key)
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data)

    def load(self, key: str) -> bytes:
        _validate_key(key)
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def delete(self, key: str) -> None:
        _validate_key(key)
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def check_ready(self) -> None:
        self.client.head_bucket(Bucket=self.bucket)


def get_storage(settings: Settings) -> StorageBackend:
    if settings.storage_backend == "local":
        return LocalStorage(settings.storage_local_dir)
    if settings.storage_backend == "s3":
        return S3Storage(settings)
    raise ValueError(f"unsupported storage backend: {settings.storage_backend}")
