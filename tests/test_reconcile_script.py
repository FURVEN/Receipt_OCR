from types import SimpleNamespace

from scripts import reconcile_stale


def test_reconcile_stale_cli_runs_all_recovery_steps(monkeypatch, capsys):
    calls: list[tuple[str, int]] = []
    fake_session = object()
    fake_storage = object()

    class SessionContext:
        def __enter__(self):
            return fake_session

        def __exit__(self, exc_type, exc, traceback):
            return False

    monkeypatch.setattr(
        reconcile_stale,
        "get_settings",
        lambda: SimpleNamespace(processing_stale_minutes=15),
    )
    monkeypatch.setattr(reconcile_stale, "get_storage", lambda settings: fake_storage)
    monkeypatch.setattr(
        reconcile_stale,
        "Session",
        lambda engine, expire_on_commit=False: SessionContext(),
    )
    monkeypatch.setattr(
        reconcile_stale,
        "recover_stale_jobs",
        lambda session, user_id, minutes: calls.append(("jobs", minutes)) or 2,
    )
    monkeypatch.setattr(
        reconcile_stale,
        "reconcile_stale_dispatches",
        lambda session, actor, minutes: calls.append(("dispatches", minutes)) or 1,
    )
    monkeypatch.setattr(
        reconcile_stale,
        "recover_stale_deletions",
        lambda session, storage, minutes: calls.append(("deletions", minutes)) or 3,
    )

    assert reconcile_stale.main() == 0
    assert calls == [("jobs", 15), ("dispatches", 15), ("deletions", 15)]
    assert "jobs=2, dispatches=1, deletions=3" in capsys.readouterr().out
