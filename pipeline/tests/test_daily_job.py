import json
from subprocess import CompletedProcess

import pytest

from pipeline import daily_job


SUMMARY = (
    "INFO run=0123456789ab Summary scraped=46 NEW=13 UPDATED=0 UNCHANGED=3 "
    "BASELINE_REQUIRED=30 added=0 updated=0 skipped=0 failed=0 pending=0 "
    "eligible_writes=0 deferred=0 baseline_pending=30.\n"
)


@pytest.fixture
def bind_sources(tmp_path, monkeypatch):
    state_dir, log_dir = tmp_path / "state", tmp_path / "container-logs"
    state_dir.mkdir()
    log_dir.mkdir()
    for name in ("state.json", "sync-state.json"):
        (state_dir / name).write_text("{}", encoding="utf-8")
    monkeypatch.setenv("DOCSYNC_STATE_DIR", str(state_dir))
    monkeypatch.setenv("DOCSYNC_LOG_DIR", str(log_dir))
    return state_dir, log_dir


@pytest.mark.parametrize(
    ("returncode", "output", "expected"),
    [
        (0, SUMMARY, 0),
        (1, SUMMARY.replace("failed=0", "failed=1"), 1),
        (125, "", 125),
        (0, SUMMARY + SUMMARY, 1),
        (0, SUMMARY.replace("added=0", "added=1"), 1),
    ],
    ids=["complete", "pipeline-error", "no-summary", "ambiguous-summary", "unexpected-write-count"],
)
def test_daily_job_keeps_raw_output_private_and_publishes_only_counters(
    tmp_path, monkeypatch, bind_sources, returncode, output, expected,
):
    private_dir, public_dir = tmp_path / "private", tmp_path / "public"
    private_message = "private host secret; Article ID 49039295567891\n"

    def run(command, *, cwd, env, stdout, stderr):
        assert cwd == daily_job.ROOT
        assert "-p" in command and command[command.index("-p") + 1] == "existing-project"
        assert "docker-compose.daily.yml" in command
        assert command[command.index("--pull") + 1] == "never"
        assert command[-4:] == ["pipeline", "-m", "pipeline.main", "--dry-run"]
        assert {"SYNC_ARTICLE_IDS=", "SYNC_AUTO_ENABLED=0", "SYNC_MAX_MUTATING_ARTICLES=0"} <= set(command)
        assert (env["DOCSYNC_STATE_DIR"], env["DOCSYNC_LOG_DIR"]) == tuple(
            str(path.resolve()) for path in bind_sources
        )
        stdout.write(private_message + output)
        return CompletedProcess(command, returncode)

    monkeypatch.setattr(daily_job.subprocess, "run", run)
    assert daily_job.main([
        "--project-name", "existing-project", "--private-dir", str(private_dir), "--public-dir", str(public_dir),
    ]) == expected
    raw_log, = private_dir.glob("*.log")
    assert raw_log.read_text(encoding="utf-8") == private_message + output
    latest = public_dir / "latest.json"
    archive, = set(public_dir.iterdir()) - {latest}
    assert archive.read_bytes() == latest.read_bytes()
    report = json.loads(latest.read_text(encoding="utf-8"))
    assert report["status"] == ("failed" if expected else "completed")
    assert report["exit_code"] == expected
    assert report["failed"] == int(expected != 0)
    assert not any(word in latest.read_text(encoding="utf-8") for word in ("secret", "49039295567891"))
    if output == SUMMARY or returncode == 1:
        assert report["baseline_pending"] == 30
        assert report["added"] == report["updated"] == report["skipped"] == 0
    else:
        assert report["baseline_pending"] is None


def test_daily_job_rejects_public_ancestor_of_private_logs(tmp_path, monkeypatch):
    monkeypatch.setattr(daily_job.subprocess, "run", lambda *args, **kwargs: pytest.fail("Docker must not run"))
    with pytest.raises(SystemExit) as error:
        daily_job.main([
            "--project-name", "existing-project", "--public-dir", str(tmp_path),
            "--private-dir", str(tmp_path / "private"),
        ])
    assert error.value.code == 2


@pytest.mark.parametrize("problem", ["missing", "relative", "same", "missing-state", "public-logs"])
def test_daily_job_rejects_unsafe_bind_sources(tmp_path, monkeypatch, bind_sources, problem):
    state_dir, log_dir = bind_sources
    if problem == "missing":
        monkeypatch.setenv("DOCSYNC_LOG_DIR", str(tmp_path / "missing"))
    elif problem == "relative":
        monkeypatch.setenv("DOCSYNC_LOG_DIR", "container-logs")
    elif problem == "same":
        monkeypatch.setenv("DOCSYNC_LOG_DIR", str(state_dir))
    elif problem == "missing-state":
        (state_dir / "sync-state.json").unlink()
    public_dir = log_dir if problem == "public-logs" else tmp_path / "public"
    monkeypatch.setattr(daily_job.subprocess, "run", lambda *args, **kwargs: pytest.fail("Docker must not run"))
    with pytest.raises(SystemExit) as error:
        daily_job.main([
            "--project-name", "existing-project",
            "--private-dir", str(tmp_path / "private"), "--public-dir", str(public_dir),
        ])
    assert error.value.code == 2
