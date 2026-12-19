"""D10: an elevated run lets standard users write the audit log."""
from __future__ import annotations

from smart_pc_diag.application.context import build_context
from smart_pc_diag.common.errors import WindowsApiError
from smart_pc_diag.config import load_config
from smart_pc_diag.windows import FakeSystemInfo
from smart_pc_diag.windows import data_folder
from smart_pc_diag.windows.commands import CommandResult, tool_path
from smart_pc_diag.windows.data_folder import USERS_SID, share_audit_log


class RecordingRunner:
    def __init__(self, fail_on: str | None = None) -> None:
        self.calls: list[tuple[str, list[str]]] = []
        self.fail_on = fail_on

    def __call__(self, tool: str, args: list[str]) -> CommandResult:
        self.calls.append((tool, args))
        if self.fail_on and args[0].endswith(self.fail_on):
            raise WindowsApiError("access denied")
        return CommandResult(0, "", "")


def test_grants_users_on_folder_and_existing_database_files(tmp_path):
    db = tmp_path / "audit.db"
    for name in ("audit.db", "audit.db-wal", "audit.db-shm"):
        (tmp_path / name).write_bytes(b"")
    runner = RecordingRunner()
    assert share_audit_log(db, runner=runner, platform="win32") == []
    targets = {args[0]: args[2] for _tool, args in runner.calls}
    assert all(tool == "icacls" for tool, _ in runner.calls)
    assert targets[str(tmp_path)] == f"{USERS_SID}:(RX,WD,AD)"      # no inheritance flags
    for name in ("audit.db", "audit.db-wal", "audit.db-shm"):
        assert targets[str(tmp_path / name)] == f"{USERS_SID}:(M)"


def test_quarantine_is_never_touched(tmp_path):
    (tmp_path / "quarantine").mkdir()
    (tmp_path / "audit.db").write_bytes(b"")
    runner = RecordingRunner()
    share_audit_log(tmp_path / "audit.db", runner=runner, platform="win32")
    assert str(tmp_path / "quarantine") not in {args[0] for _tool, args in runner.calls}
    assert not any("(OI)" in args[2] or "(CI)" in args[2] for _tool, args in runner.calls)


def test_skips_files_that_do_not_exist(tmp_path):
    (tmp_path / "audit.db").write_bytes(b"")
    runner = RecordingRunner()
    share_audit_log(tmp_path / "audit.db", runner=runner, platform="win32")
    assert [args[0] for _tool, args in runner.calls] == [str(tmp_path), str(tmp_path / "audit.db")]


def test_failure_is_reported_not_raised(tmp_path):
    (tmp_path / "audit.db").write_bytes(b"")
    problems = share_audit_log(tmp_path / "audit.db", runner=RecordingRunner(fail_on="audit.db"),
                               platform="win32")
    assert len(problems) == 1 and "audit.db" in problems[0]


def test_does_nothing_off_windows_or_in_memory(tmp_path):
    runner = RecordingRunner()
    assert share_audit_log(tmp_path / "audit.db", runner=runner, platform="linux") == []
    assert share_audit_log(":memory:", runner=runner, platform="win32") == []
    assert runner.calls == []


def test_icacls_is_an_allowed_system_tool():
    assert tool_path("icacls").lower().endswith(r"system32\icacls.exe")


def test_build_context_shares_log_only_when_elevated(monkeypatch, tmp_path):
    seen: list[str] = []
    monkeypatch.setattr("smart_pc_diag.application.context.share_audit_log",
                        lambda path: seen.append(str(path)) or [])
    db = tmp_path / "audit.db"
    build_context(load_config(), FakeSystemInfo(admin=False), database_path=db).close()
    assert seen == []
    build_context(load_config(), FakeSystemInfo(admin=True), database_path=db).close()
    assert seen == [str(db)]


def test_module_exposes_users_sid():
    assert data_folder.USERS_SID == "*S-1-5-32-545"
