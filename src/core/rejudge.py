"""Judging the runs of a finished session, for the first time or again."""

from __future__ import annotations

import json
from pathlib import Path

from config.jsonc import write_json
from config.values import ConfigError
from quality.judge import Judge, JudgedRun
from reporting.summary import write_summary

from .session import log, record_quality


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def rejudge(session_dir: Path, judge: Judge, only: list[str] | None, force: bool) -> int:
    if not (session_dir / "summary.json").is_file():
        raise ConfigError(f"{session_dir} is not a session folder (no summary.json)")
    data = _read(session_dir / "summary.json")
    for run in data["runs"]:
        if only and run["test_id"] not in only and run["run"] not in only:
            continue
        if run.get("quality_score") is not None and not force:
            continue
        run_dir = session_dir / run["run"]
        meta = _read(run_dir / "run.json")
        checks_file = run_dir / "checks.json"
        log(f"[{run['run']}] judging…")
        record_quality(run, judge.review(run_dir, JudgedRun(
            title=meta["title"], mode=meta["mode"], prompt=meta["prompt"], rubric=meta.get("rubric") or "",
            expected=meta.get("expected"), checks=_read(checks_file) if checks_file.exists() else [],
            status=run.get("status"), tools=(meta.get("test") or {}).get("vars", {}).get("judge_tools")), log))
        write_json(run_dir / "metrics.json", run)
    write_summary(session_dir, data["session"], data["runs"])
    log(f"Summary updated: {session_dir / 'summary.md'}")
    return 0
