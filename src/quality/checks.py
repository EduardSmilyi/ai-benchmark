"""Automatic checks listed in a task's ## Checks section.

Each check is a JSON object with a "type" and an optional display "label":
  regex / not_regex   {"pattern", "target"?, "flags"?: "i", "min_count"?}
  json                {"target"?, "required"?: {key: type}, "equals"?: {key: value}, "exact_keys"?: bool}
  python_tests        {"code": "assert f(1) == 2 ...", "block"?: "last"|"first"}
  shell               {"cmd", "cwd"?: "{workspace}", "timeout_s"?: 600, "expect_exit"?: 0, "pattern"?}
  file_exists         {"glob", "min_count"?: 1}
  tool_call           {"name", "args"?: {key: substring}, "min_count"?: 1, "max_count"?}
  word_count          {"target"?, "min"?, "max"?}
  url_count           {"target"?, "min": 1}
Targets: "answer" (final answer, default), "all" (every turn), "turn:N", "file:<glob>",
or several joined with "+", e.g. "answer+file:answer.md". Strings get {workspace}, {run_dir},
{python} (this interpreter, quoted) and {venv_python} (workspace/.venv interpreter, quoted).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from config.jsonc import write_json
from config.values import substitute
from core.models import DriverResult
from core.workspace import find_files

TYPE_NAMES = {"str": str, "string": str, "int": int, "integer": int, "number": (int, float), "float": (int, float),
              "bool": bool, "boolean": bool, "list": list, "array": list, "dict": dict, "object": dict}
NO_LIMIT = 10**9
PASSED_MARK = "ALL TESTS PASSED"

Outcome = tuple[bool, str]  # (passed, detail)


@dataclass
class CheckContext:
    index: int
    check: dict  # with placeholders filled in
    result: DriverResult
    run_dir: Path
    workspace: Path

    def text(self, default: str = "answer") -> str:
        """The text selected by the check's "target"."""
        parts = []
        for target in (self.check.get("target") or default).split("+"):
            target = target.strip()
            kind, _, arg = target.partition(":")
            if target == "answer":
                parts.append(self.result.answer)
            elif target == "all":
                parts.append("\n\n".join(self.result.answers) or self.result.answer)
            elif kind == "turn" and arg:
                i = int(arg) - 1
                parts.append(self.result.answers[i] if 0 <= i < len(self.result.answers) else "")
            elif kind == "file" and arg:
                parts += [p.read_text(encoding="utf-8", errors="replace") for p in find_files(self.workspace, arg)
                          if p.is_file() and p.stat().st_size < 2_000_000]
            else:
                raise ValueError(f"unknown target {target!r}")
        return "\n\n".join(parts)

    def run(self, cmd: str | list[str], cwd: Path, default_timeout: float) -> tuple[int | None, str]:
        """(exit code or None on timeout, output); also written to checks/NN_<type>.log."""
        timeout = float(self.check.get("timeout_s", default_timeout))
        code: int | None = None
        try:
            p = subprocess.run(cmd, cwd=cwd, shell=isinstance(cmd, str), capture_output=True, timeout=timeout,
                               text=True, encoding="utf-8", errors="replace", env={**os.environ, "CI": "1"})
            out = (p.stdout or "") + ("\n[stderr]\n" + p.stderr if p.stderr else "")
            code = p.returncode
        except subprocess.TimeoutExpired as e:
            out = f"TIMEOUT after {timeout}s\n" + str(e.stdout or "")
        logs = self.run_dir / "checks"
        logs.mkdir(exist_ok=True)
        (logs / f"{self.index:02d}_{self.check['type']}.log").write_text(
            f"$ {cmd}\n(cwd {cwd})\nexit {code}\n\n{out}", encoding="utf-8")
        return code, out


def extract_json(text: str) -> Any:
    """First JSON value in a reply: a fenced block, the whole text, or the outermost {…} or […]."""
    m = re.search(r"```(?:json)?\s*\n(.*?)\n```", text, re.S)
    candidates = [m.group(1)] if m else []
    candidates.append(text.strip())
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    if start >= 0:
        candidates.append(text[start:text.rfind("}" if text[start] == "{" else "]") + 1])
    for c in candidates:
        try:
            return json.loads(c)
        except json.JSONDecodeError:
            continue
    raise ValueError("no JSON found")


def _same(got: Any, want: Any) -> bool:
    """Lenient equality: numbers compare numerically (1e-6), strings case- and space-insensitively."""
    if isinstance(want, (int, float)) and not isinstance(want, bool):
        try:
            g = float(str(got).replace(",", "").replace("%", "").strip())
            return abs(g - float(want)) <= 1e-6 * max(1.0, abs(float(want)))
        except (TypeError, ValueError):
            return False
    if isinstance(want, str):
        return " ".join(str(got).split()).lower() == " ".join(want.split()).lower()
    return got == want


def _exit_detail(code: int | None, output: str, passed: bool) -> str:
    return f"exit {code}" + ("" if passed else ": " + output.strip()[-400:])


# ---- check types

def _regex(ctx: CheckContext) -> Outcome:
    chk = ctx.check
    flags = re.S | (re.I if "i" in chk.get("flags", "i") else 0) | (re.M if "m" in chk.get("flags", "") else 0)
    n = len(re.findall(chk["pattern"], ctx.text(), flags))
    passed = n == 0 if chk["type"] == "not_regex" else n >= int(chk.get("min_count", 1))
    return passed, f"{n} match(es)"


def _json(ctx: CheckContext) -> Outcome:
    chk, data = ctx.check, extract_json(ctx.text())
    fields = data if isinstance(data, dict) else {}
    required = chk.get("required") or {}
    problems = []
    for k, type_name in required.items():
        if k not in fields:
            problems.append(f"missing {k}")
        elif type_name and not isinstance(fields[k], TYPE_NAMES.get(type_name, object)):
            problems.append(f"{k} is not {type_name}")
    for k, want in (chk.get("equals") or {}).items():
        if not _same(fields.get(k), want):
            problems.append(f"{k}={fields.get(k)!r}, expected {want!r}")
    extra = sorted(set(fields) - set(required))
    if chk.get("exact_keys") and extra:
        problems.append(f"unexpected keys {extra}")
    return not problems, "; ".join(problems) or "valid"


def _python_tests(ctx: CheckContext) -> Outcome:
    blocks = [m.group(2) for m in re.finditer(r"```([\w+-]*)[^\n]*\n(.*?)```", ctx.text(default="all"), re.S)
              if m.group(1).lower() in ("python", "py", "")]
    if not blocks:
        return False, "no python code block in answer"
    code = blocks[0 if ctx.check.get("block") == "first" else -1]
    test_file = ctx.workspace / f"check{ctx.index}_test.py"
    test_file.write_text(f"{code}\n\n# ---- harness tests ----\n{ctx.check['code']}\nprint('{PASSED_MARK}')\n",
                         encoding="utf-8")
    exit_code, out = ctx.run([sys.executable, "-I", str(test_file)], ctx.workspace, 60)
    passed = exit_code == 0 and PASSED_MARK in out
    return passed, _exit_detail(exit_code, out, passed)


def _shell(ctx: CheckContext) -> Outcome:
    chk = ctx.check
    cwd = Path(chk.get("cwd") or ctx.workspace)
    if not cwd.is_dir():
        return False, f"cwd does not exist: {cwd}"
    exit_code, out = ctx.run(chk["cmd"], cwd, 600)
    passed = exit_code == int(chk.get("expect_exit", 0))
    if passed and chk.get("pattern"):
        passed = re.search(chk["pattern"], out, re.I | re.S) is not None
    return passed, _exit_detail(exit_code, out, passed)


def _file_exists(ctx: CheckContext) -> Outcome:
    n = len(find_files(ctx.workspace, ctx.check["glob"]))
    return n >= int(ctx.check.get("min_count", 1)), f"{n} found"


def _tool_call(ctx: CheckContext) -> Outcome:
    chk, calls = ctx.check, ctx.result.tool_calls

    def matches(call: dict) -> bool:
        args = call.get("input") if isinstance(call.get("input"), dict) else {}
        return call.get("name") == chk["name"] and all(
            str(v).lower() in str(args.get(k, "")).lower() for k, v in (chk.get("args") or {}).items())

    n = sum(map(matches, calls))
    passed = int(chk.get("min_count", 1)) <= n <= int(chk.get("max_count", NO_LIMIT))
    return passed, f"{n} matching call(s) of {len(calls)}"


def _word_count(ctx: CheckContext) -> Outcome:
    n = len(re.findall(r"\w+", ctx.text()))
    return int(ctx.check.get("min", 0)) <= n <= int(ctx.check.get("max", NO_LIMIT)), f"{n} words"


def _url_count(ctx: CheckContext) -> Outcome:
    n = len(set(re.findall(r"https?://[^\s)\]>\"']+", ctx.text())))
    return n >= int(ctx.check.get("min", 1)), f"{n} distinct URL(s)"


CHECK_TYPES: dict[str, Callable[[CheckContext], Outcome]] = {
    "regex": _regex, "not_regex": _regex, "json": _json, "python_tests": _python_tests, "shell": _shell,
    "file_exists": _file_exists, "tool_call": _tool_call, "word_count": _word_count, "url_count": _url_count,
}


def run_check(index: int, check: dict, res: DriverResult, run_dir: Path, ws: Path) -> dict:
    venv_python = ws / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    check = substitute(check, {"workspace": str(ws), "run_dir": str(run_dir), "venv_python": f'"{venv_python}"',
                               "python": f'"{sys.executable}"'})
    kind = check.get("type")
    subject = next((check[k] for k in ("pattern", "cmd", "glob", "name") if check.get(k)), "")
    run = CHECK_TYPES.get(kind)
    try:
        passed, detail = run(CheckContext(index, check, res, run_dir, ws)) if run else (False, f"unknown check type {kind!r}")
    except Exception as e:  # noqa: BLE001 - a broken check counts as failed
        passed, detail = False, f"{type(e).__name__}: {e}"
    return {"index": index, "type": kind, "name": check.get("label") or f"{kind}:{subject}"[:120],
            "passed": passed, "detail": detail}


def run_checks(checks: list[dict], res: DriverResult, run_dir: Path, ws: Path, log=print) -> list[dict]:
    results = []
    for i, chk in enumerate(checks, 1):
        r = run_check(i, chk, res, run_dir, ws)
        log(f"      check {i} {r['name'][:60]}: {'PASS' if r['passed'] else 'FAIL'} ({r['detail'][:80]})")
        results.append(r)
    write_json(run_dir / "checks.json", results)
    return results
