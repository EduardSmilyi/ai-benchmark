"""Task files: Markdown with a front matter block and ## sections.

    ---
    id: csharp-cli
    title: C# algorithmic CLI tool
    timeout_min: 60
    tags: [code, csharp]
    ---
    ## System        (optional, mcp: system message)
    ## Prompt        (first user message; {vars} are substituted)
    ## Turn 2 ...    (optional, mcp: further user messages, in order)
    ## Tools         (optional, mcp: ```json {"tools": [...], "results": {...}} ```)
    ## Image         (optional, mcp: image paths, one per line, relative to the MD file)
    ## Expected      (optional: reference answer, given to the judge)
    ## Rubric        (given to the judge)
    ## Checks        (optional: ```json [ {...}, ... ] ``` automatic checks)
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .values import ConfigError, substitute

KNOWN_SECTIONS = ("system", "prompt", "tools", "image", "expected", "rubric", "checks", "notes")
SETTING_KEYS = ("id", "title", "tags", "timeout_min", "repeat", "max_turns", "enabled", "params", "vars")


@dataclass
class Task:
    id: str
    title: str
    file: Path
    meta: dict
    system: str | None
    prompt: str
    turns: list[str]
    tools: list[dict] | None
    tool_results: dict
    images: list[Path]
    expected: str | None
    rubric: str
    checks: list[dict]
    # effective settings after plan / CLI overrides
    timeout_min: float = 30.0
    repeat: int = 1
    max_turns: int | None = None
    params: dict = field(default_factory=dict)
    vars: dict = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    enabled: bool = True

    def summary(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "file": str(self.file),
            "tags": self.tags,
            "timeout_min": self.timeout_min,
            "repeat": self.repeat,
            "max_turns": self.max_turns,
            "params": self.params,
            "vars": self.vars,
            "turns": 1 + len(self.turns),
            "tools": [t.get("function", t).get("name") for t in (self.tools or [])],
            "images": [str(i) for i in self.images],
            "checks": [c.get("type") for c in self.checks],
        }


def _parse_scalar(value: str) -> Any:
    v = value.strip()
    if v == "":
        return ""
    if v[0] in "{[\"" or v in ("true", "false", "null") or re.fullmatch(r"-?\d+(\.\d+)?", v):
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            pass
    if v.startswith("[") and v.endswith("]"):
        return [s.strip().strip("'\"") for s in v[1:-1].split(",") if s.strip()]
    return v.strip("'\"")


def _fenced_json(text: str, where: str) -> Any:
    m = re.search(r"```(?:json|jsonc)?\s*\n(.*?)\n```", text, re.S)
    body = m.group(1) if m else text
    try:
        return json.loads(body)
    except json.JSONDecodeError as e:
        raise ConfigError(f"{where}: invalid JSON ({e})") from e


def _split_front_matter(text: str, path: Path) -> tuple[dict[str, Any], str]:
    """(front matter, rest of the file)."""
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            raise ConfigError(f"{path}: bad front matter line: {line!r}")
        k, v = line.split(":", 1)
        meta[k.strip()] = _parse_scalar(v)
    return meta, text[m.end():]


def _split_sections(text: str) -> tuple[dict[str, str], list[str]]:
    """(known ## sections by lower-case name, "Turn N" bodies in order). Other headings are ignored."""
    sections: dict[str, str] = {}
    turns: list[tuple[int, str]] = []
    parts = re.split(r"^##[ \t]+(.+?)[ \t]*$", text, flags=re.M)
    for name, body in zip(parts[1::2], parts[2::2]):
        key = name.strip().lower()
        body = body.strip("\n")
        tm = re.fullmatch(r"turn\s+(\d+)", key)
        if tm:
            turns.append((int(tm.group(1)), body.strip()))
        elif key in KNOWN_SECTIONS:
            sections[key] = body
    return sections, [b for _, b in sorted(turns)]


def parse_task_file(path: Path) -> Task:
    text = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    meta, text = _split_front_matter(text, path)
    sections, turns = _split_sections(text)
    if not sections.get("prompt", "").strip():
        raise ConfigError(f"{path}: missing '## Prompt' section")

    tools, tool_results = None, {}
    if "tools" in sections:
        t = _fenced_json(sections["tools"], f"{path} ## Tools")
        if isinstance(t, list):
            tools = t
        else:
            tools, tool_results = t.get("tools"), t.get("results", {})

    images = []
    for line in sections.get("image", "").splitlines():
        line = line.strip().lstrip("-* ").strip()
        if line:
            images.append((path.parent / line).resolve())

    checks = []
    if sections.get("checks", "").strip():
        checks = _fenced_json(sections["checks"], f"{path} ## Checks")
        if not isinstance(checks, list):
            raise ConfigError(f"{path}: ## Checks must be a JSON list")

    tags = meta.get("tags", [])
    return Task(
        id=str(meta.get("id") or path.stem),
        title=str(meta.get("title") or path.stem),
        file=path,
        meta=meta,
        system=sections.get("system", "").strip() or None,
        prompt=sections["prompt"].strip(),
        turns=turns,
        tools=tools,
        tool_results=tool_results,
        images=images,
        expected=sections.get("expected", "").strip() or None,
        rubric=sections.get("rubric", "").strip(),
        checks=checks,
        tags=tags if isinstance(tags, list) else [str(tags)],
    )


def apply_settings(task: Task, defaults: dict, *layers: dict) -> Task:
    """Merge settings, lowest priority first: plan defaults, front matter, plan entry, CLI."""
    merged: dict[str, Any] = {"params": {}, "vars": {}}
    for layer in (defaults, task.meta, *layers):
        for k, v in (layer or {}).items():
            if v is None:
                continue
            if k in ("params", "vars") and isinstance(v, dict):
                merged[k].update(v)
            else:
                merged[k] = v
    if "id" in merged:
        task.id = str(merged["id"])
    task.timeout_min = float(merged.get("timeout_min", task.timeout_min))
    task.repeat = max(1, int(merged.get("repeat", task.repeat)))
    if merged.get("max_turns") is not None:
        task.max_turns = int(merged["max_turns"])
    task.enabled = bool(merged.get("enabled", True))
    task.params = merged["params"]
    task.vars = merged["vars"]
    # front-matter keys that are not settings act as default vars
    for k, v in task.meta.items():
        if k not in SETTING_KEYS:
            task.vars.setdefault(k, v)
    return task


def render(text: str, task: Task, extra: dict | None = None) -> str:
    mapping = {k: str(v) for k, v in task.vars.items()}
    mapping.update(extra or {})
    return substitute(text, mapping)
