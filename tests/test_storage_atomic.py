import pytest

from app import storage as storage_module
from app.storage import LocalStorage


def test_local_storage_replace_failure_preserves_previous_object(tmp_path, monkeypatch):
    storage = LocalStorage(tmp_path)
    key = "users/1/jobs/1/source.txt"
    storage.save(key, b"original")

    def fail_replace(source, destination):
        raise OSError("replace interrupted")

    monkeypatch.setattr(storage_module.os, "replace", fail_replace)
    with pytest.raises(OSError, match="interrupted"):
        storage.save(key, b"partial replacement")

    assert storage.load(key) == b"original"
    assert not list((tmp_path / "users" / "1" / "jobs" / "1").glob("*.tmp"))


def test_local_storage_delete_is_idempotent(tmp_path):
    storage = LocalStorage(tmp_path)
    storage.delete("users/1/jobs/1/missing.txt")
    storage.delete("users/1/jobs/1/missing.txt")
