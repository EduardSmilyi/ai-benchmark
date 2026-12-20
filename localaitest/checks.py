"""Automatic checks listed in a test's ## Checks section.

Each check is a JSON object with a "type" and an optional display "label":
  regex / not_regex   {"pattern", "target"?, "flags"?: "i", "min_count"?}
  json                {"target"?, "required"?: {key: type}, "equals"?: {key: value}}
  python_tests        {"code": "assert f(1) == 2 ...", "block"?: "last"|"first"}
  shell               {"cmd", "cwd"?: "{workspace}", "timeout_s"?: 600, "expect_exit"?: 0, "pattern"?}
  file_exists         {"glob", "min_count"?: 1}
  tool_call           {"name", "args"?: {key: substring}, "min_count"?: 1}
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
from pathlib import Path
from typing import Any

from .config import substitute
from .drivers import DriverResult
from .metrics import SKIP_DIRS

TYPE_NAMES = {"str": str, "string": str, "int": int, "integer": int, "number": (int, float), "float": (int, float),
              "bool": bool, "boolean": bool, "list": list, "array": list, "dict": dict, "object": dict}


def _glob(ws: Path, pattern: str) -> list[Path]:
    """Glob inside the workspace, skipping dependency/build folders (node_modules, .venv, bin, obj, …)
    unless the pattern names them explicitly."""
    named = set(re.split(r"[\\/]", pattern))
    out = []
    for p in sorted(ws.glob(pattern)):
        parts = p.relative_to(ws).parts[:-1]
        if any(part in SKIP_DIRS and part not in named for part in parts):
            continue
        out.append(p)
    return out


def _target_text(target: str, res: DriverResult, ws: Path) -> str:
    parts = []
    for t in (target or "answer").split("+"):
        t = t.strip()
        if t == "answer":
            parts.append(res.answer)
        elif t == "all":
            parts.append("\n\n".join(res.answers) or res.answer)
        elif t.startswith("turn:"):
            i = int(t[5:]) - 1
            parts.append(res.answers[i] if 0 <= i < len(res.answers) else "")
        elif t.startswith("file:"):
            for p in _glob(ws, t[5:]):
                if p.is_file() and p.stat().st_size < 2_000_000:
                    parts.append(p.read_text(encoding="utf-8", errors="replace"))
        else:
            raise ValueError(f"unknown target {t!r}")
    return "\n\n".join(parts)


def extract_json(text: str) -> Any:
    m = re.search(r"```(?:json)?\s*\n(.*?)\n```", text, re.S)
    candidates = [m.group(1)] if m else []
    candidates.append(text.strip())
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    if start >= 0:
        candidates.append(text[start:text.rfind("}" if text[start] == "{" else "]") + 1])
    for c in candidates:
        try:
            return json.loads(c)
        except (json.JSONDecodeError, TypeError):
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
        return re.sub(r"\s+", " ", str(got)).strip().lower() == re.sub(r"\s+", " ", want).strip().lower()
    return got == want


def _code_block(text: str, which: str, langs=("python", "py", "")) -> str | None:
    blocks = [m.group(2) for m in re.finditer(r"```([\w+-]*)[^\n]*\n(.*?)```", text, re.S) if m.group(1).lower() in langs]
    if not blocks:
        return None
    return blocks[0] if which == "first" else blocks[-1]


def _run(cmd: str | list, cwd: Path, timeout: float, log: Path) -> tuple[int | None, str]:
    try:
        p = subprocess.run(cmd, cwd=cwd, shell=isinstance(cmd, str), capture_output=True, timeout=timeout,
                           text=True, encoding="utf-8", errors="replace", env={**os.environ, "CI": "1"})
        out = (p.stdout or "") + ("\n[stderr]\n" + p.stderr if p.stderr else "")
        code: int | None = p.returncode
    except subprocess.TimeoutExpired as e:
        out = f"TIMEOUT after {timeout}s\n" + str(e.stdout or "")
        code = None
    log.write_text(f"$ {cmd}\n(cwd {cwd})\nexit {code}\n\n{out}", encoding="utf-8")
    return code, out


def run_check(i: int, chk: dict, res: DriverResult, run_dir: Path, ws: Path) -> dict:
    venv_py = ws / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    chk = substitute(chk, {"workspace": str(ws), "run_dir": str(run_dir), "venv_python": f'"{venv_py}"',
                           "python": f'"{sys.executable}"'})
    typ = chk.get("type")
    name = chk.get("label") or f"{typ}:{chk.get('pattern') or chk.get('cmd') or chk.get('glob') or chk.get('name') or ''}"[:120]
    out: dict[str, Any] = {"index": i, "type": typ, "name": name, "passed": False, "detail": ""}
    logs = run_dir / "checks"
    try:
        if typ in ("regex", "not_regex"):
            text = _target_text(chk.get("target", "answer"), res, ws)
            flags = re.S | (re.I if "i" in chk.get("flags", "i") else 0) | (re.M if "m" in chk.get("flags", "") else 0)
            n = len(re.findall(chk["pattern"], text, flags))
            need = int(chk.get("min_count", 1))
            out["passed"] = (n >= need) if typ == "regex" else (n == 0)
            out["detail"] = f"{n} match(es)"
        elif typ == "json":
            data = extract_json(_target_text(chk.get("target", "answer"), res, ws))
            problems = []
            for k, tname in (chk.get("required") or {}).items():
                if not isinstance(data, dict) or k not in data:
                    problems.append(f"missing {k}")
                elif tname and not isinstance(data[k], TYPE_NAMES.get(tname, object)):
                    problems.append(f"{k} is not {tname}")
            for k, v in (chk.get("equals") or {}).items():
                got = data.get(k) if isinstance(data, dict) else None
                if not _same(got, v):
                    problems.append(f"{k}={got!r}, expected {v!r}")
            if chk.get("exact_keys") and isinstance(data, dict):
                extra = set(data) - set(chk.get("required") or {})
                if extra:
                    problems.append(f"unexpected keys {sorted(extra)}")
            out["passed"] = not problems
            out["detail"] = "; ".join(problems) or "valid"
        elif typ == "python_tests":
            code = _code_block(_target_text(chk.get("target", "all"), res, ws), chk.get("block", "last"))
            if code is None:
                out["detail"] = "no python code block in answer"
            else:
                logs.mkdir(exist_ok=True)
                test_file = ws / f"check{i}_test.py"
                test_file.write_text(code + "\n\n# ---- harness tests ----\n" + chk["code"] + "\nprint('ALL TESTS PASSED')\n",
                                     encoding="utf-8")
                rc, txt = _run([sys.executable, "-I", str(test_file)], ws, float(chk.get("timeout_s", 60)),
                               logs / f"{i:02d}_python_tests.log")
                out["passed"] = rc == 0 and "ALL TESTS PASSED" in txt
                out["detail"] = f"exit {rc}" + ("" if out["passed"] else ": " + txt.strip()[-400:])
        elif typ == "shell":
            logs.mkdir(exist_ok=True)
            cwd = Path(chk.get("cwd") or ws)
            if not cwd.is_dir():
                out["detail"] = f"cwd does not exist: {cwd}"
            else:
                rc, txt = _run(chk["cmd"], cwd, float(chk.get("timeout_s", 600)), logs / f"{i:02d}_shell.log")
                ok = rc == int(chk.get("expect_exit", 0))
                if ok and chk.get("pattern"):
                    ok = re.search(chk["pattern"], txt, re.I | re.S) is not None
                out["passed"] = ok
                out["detail"] = f"exit {rc}" + ("" if ok else ": " + txt.strip()[-400:])
        elif typ == "file_exists":
            found = _glob(ws, chk["glob"])
            out["passed"] = len(found) >= int(chk.get("min_count", 1))
            out["detail"] = f"{len(found)} found"
        elif typ == "tool_call":
            hits = 0
            for c in res.tool_calls:
                if c.get("name") != chk["name"]:
                    continue
                args = c.get("input") if isinstance(c.get("input"), dict) else {}
                if all(str(v).lower() in str(args.get(k, "")).lower() for k, v in (chk.get("args") or {}).items()):
                    hits += 1
            out["passed"] = int(chk.get("min_count", 1)) <= hits <= int(chk.get("max_count", 10**9))
            out["detail"] = f"{hits} matching call(s) of {len(res.tool_calls)}"
        elif typ == "word_count":
            n = len(re.findall(r"\w+", _target_text(chk.get("target", "answer"), res, ws)))
            out["passed"] = int(chk.get("min", 0)) <= n <= int(chk.get("max", 10**9))
            out["detail"] = f"{n} words"
        elif typ == "url_count":
            urls = set(re.findall(r"https?://[^\s)\]>\"']+", _target_text(chk.get("target", "answer"), res, ws)))
            out["passed"] = len(urls) >= int(chk.get("min", 1))
            out["detail"] = f"{len(urls)} distinct URL(s)"
        else:
            out["detail"] = f"unknown check type {typ!r}"
    except Exception as e:  # noqa: BLE001
        out["detail"] = f"{type(e).__name__}: {e}"
    return out


def run_checks(checks: list[dict], res: DriverResult, run_dir: Path, ws: Path, log=print) -> list[dict]:
    results = []
    for i, chk in enumerate(checks, 1):
        r = run_check(i, chk, res, run_dir, ws)
        log(f"      check {i} {r['name'][:60]}: {'PASS' if r['passed'] else 'FAIL'} ({r['detail'][:80]})")
        results.append(r)
    (run_dir / "checks.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    return results
