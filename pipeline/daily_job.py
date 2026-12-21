"""Run the daily discovery job on the Docker host and publish its counters."""

import argparse
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile


ROOT = Path(__file__).resolve().parents[1]
COUNTERS = ("scraped", "NEW", "UPDATED", "UNCHANGED", "BASELINE_REQUIRED",
            "added", "updated", "skipped", "failed", "baseline_pending")
SUMMARY = re.compile(
    r"INFO run=([a-f0-9]{12}) Summary "
    + " ".join(rf"{key}=(\d+)" for key in COUNTERS[:-1])
    + r" pending=\d+ eligible_writes=\d+ deferred=\d+ baseline_pending=(\d+)\."
)


def build_report(log_path: Path, exit_code: int, started_at: str) -> dict:
    report = {
        "started_at": started_at,
        "mode": "dry-run",
        "status": "failed",
        "exit_code": exit_code or 1,
        "run_id": None,
        **dict.fromkeys(COUNTERS),
    }
    report["failed"] = 1
    summaries = []
    with log_path.open(encoding="utf-8", errors="replace") as log:
        for line in log:
            match = SUMMARY.fullmatch(line.strip())
            if match:
                summaries.append(match)
    if len(summaries) != 1:
        return report
    run_id, *values = summaries[0].groups()
    counts = dict(zip(COUNTERS, map(int, values), strict=True))
    if (
        any(counts[key] for key in ("added", "updated", "skipped"))
        or counts["baseline_pending"] != counts["BASELINE_REQUIRED"]
        or counts["failed"] != int(exit_code != 0)
    ):
        return report
    return {
        **report, **counts, "run_id": run_id, "exit_code": exit_code,
        "status": "failed" if exit_code else "completed",
    }


def publish(path: Path, report: dict) -> None:
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            json.dump(report, output, indent=2)
            output.write("\n")
        temporary.chmod(0o644)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def paths_overlap(first: Path, second: Path) -> bool:
    return first.is_relative_to(second) or second.is_relative_to(first)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-name", required=True, help="Existing Compose project name.")
    parser.add_argument("--private-dir", type=Path, required=True, help="Host directory for private Docker output.")
    parser.add_argument("--public-dir", type=Path, required=True, help="Directory served by the web server.")
    parser.add_argument("--scrape-limit", type=int, default=46)
    args = parser.parse_args(argv)
    private_dir, public_dir = args.private_dir.resolve(), args.public_dir.resolve()
    if paths_overlap(private_dir, public_dir):
        parser.error("Private and public directories must be separate.")
    if args.scrape_limit < 1:
        parser.error("Scrape limit must be positive.")
    binds = {}
    for variable in ("DOCSYNC_STATE_DIR", "DOCSYNC_LOG_DIR"):
        directory = Path(os.getenv(variable, ""))
        if not directory.is_absolute() or not directory.is_dir():
            parser.error(f"{variable} must be an existing absolute directory.")
        binds[variable] = directory.resolve()
    state_dir, log_dir = binds["DOCSYNC_STATE_DIR"], binds["DOCSYNC_LOG_DIR"]
    if any(paths_overlap(state_dir, path) for path in (log_dir, private_dir, public_dir)):
        parser.error("The state directory must be separate from job outputs.")
    if paths_overlap(log_dir, public_dir):
        parser.error("The container log directory must be separate from public reports.")
    if not all((state_dir / name).is_file() for name in ("state.json", "sync-state.json")):
        parser.error("The existing state directory must contain state.json and sync-state.json.")

    started = datetime.now(timezone.utc)
    stamp = started.strftime("%Y%m%dT%H%M%S%fZ")
    private_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    public_dir.mkdir(mode=0o755, parents=True, exist_ok=True)
    command = [
        "docker", "compose", "-p", args.project_name, "-f", "docker-compose.yml",
        "-f", "docker-compose.daily.yml", "run", "--rm", "--no-deps", "--pull", "never", "-T",
        "-e", "SYNC_AUTO_ENABLED=0", "-e", "SYNC_ARTICLE_IDS=",
        "-e", "SYNC_MAX_MUTATING_ARTICLES=0", "-e", f"SYNC_SCRAPE_LIMIT={args.scrape_limit}",
        "--entrypoint", "python", "pipeline", "-m", "pipeline.main", "--dry-run",
    ]
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=private_dir, prefix=f"{stamp}-", suffix=".log", delete=False,
    ) as raw:
        try:
            env = {**os.environ, **{key: str(path) for key, path in binds.items()}}
            exit_code = subprocess.run(command, cwd=ROOT, env=env, stdout=raw, stderr=subprocess.STDOUT).returncode
        except OSError as error:
            raw.write(f"Could not launch Docker ({type(error).__name__}).\n")
            exit_code = 1
    report = build_report(Path(raw.name), exit_code, started.isoformat())
    publish(public_dir / f"{stamp}.json", report)
    publish(public_dir / "latest.json", report)
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
