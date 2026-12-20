"""Plan files: which tasks to run, with optional overrides per task."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .jsonc import load_json
from .task import Task, apply_settings, parse_task_file
from .values import MODES, ConfigError, expand_path


@dataclass
class PlanEntry:
    file: Path
    overrides: dict


@dataclass
class Plan:
    path: Path
    name: str
    mode: str
    description: str
    defaults: dict
    entries: list[PlanEntry]


def load_plan(path: str | Path) -> Plan:
    p = Path(path).resolve()
    raw = load_json(p)
    if not isinstance(raw, dict):
        raise ConfigError(f"{p}: test plan must be a JSON object")
    if raw.get("mode") not in MODES:
        raise ConfigError(f"{p}: 'mode' must be one of {MODES}")
    tests = raw.get("tests")
    if not isinstance(tests, list) or not tests:
        raise ConfigError(f"{p}: 'tests' must be a non-empty list")
    entries = []
    for i, t in enumerate(tests):
        if isinstance(t, str):
            t = {"file": t}
        if not isinstance(t, dict) or not t.get("file"):
            raise ConfigError(f"{p}: tests[{i}] needs a 'file'")
        f = expand_path(t["file"], p.parent)
        if not f.is_file():
            raise ConfigError(f"{p}: tests[{i}] file not found: {f}")
        entries.append(PlanEntry(file=f, overrides={k: v for k, v in t.items() if k != "file"}))
    return Plan(
        path=p,
        name=str(raw.get("name") or p.stem),
        mode=raw["mode"],
        description=str(raw.get("description", "")),
        defaults=dict(raw.get("defaults", {})),
        entries=entries,
    )


def build_tasks(plan: Plan, cli_overrides: dict | None = None, only: list[str] | None = None) -> list[Task]:
    """Tasks of a plan with effective settings; `only` selects by id or tag (disabled tasks included)."""
    tasks = []
    for e in plan.entries:
        task = apply_settings(parse_task_file(e.file), plan.defaults, e.overrides, cli_overrides or {})
        if only:
            selected = task.id in only or any(t in only for t in task.tags)
        else:
            selected = task.enabled
        if selected:
            tasks.append(task)
    ids = [t.id for t in tasks]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise ConfigError(f"Duplicate test ids in plan: {sorted(dup)} (give an 'id' override in the plan)")
    missing = [o for o in only or [] if o not in ids and not any(o in t.tags for t in tasks)]
    if missing:
        raise ConfigError(f"--only: no test with id/tag {missing}")
    return tasks
