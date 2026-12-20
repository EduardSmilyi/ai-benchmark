import json
import sys

import pytest

from core.models import DriverResult
from core.workspace import find_files, list_files, scan_workspace
from quality.checks import CHECK_TYPES, run_check, run_checks
from quality.judge import Judge, JudgedRun, build_prompt, parse_verdict

REPLY = 'See https://a.io/x and https://b.io.\n```json\n{"n": "1,000", "s": "A  b", "ok": true}\n```'
CODE = "```python\ndef f():\n    return 1\n```"
CALLS = [{"name": "weather", "input": {"city": "Kyiv, UA"}}]
PY = "{python} -c "


@pytest.mark.parametrize("check, passed", [
    ({"type": "regex", "pattern": "SEE"}, True),
    ({"type": "regex", "pattern": "SEE", "flags": ""}, False),
    ({"type": "regex", "pattern": "https", "min_count": 3}, False),
    ({"type": "regex", "pattern": "first", "target": "turn:1"}, True),
    ({"type": "regex", "pattern": "note", "target": "answer+file:**/*.txt"}, True),
    ({"type": "regex", "pattern": "x", "target": "bogus"}, False),
    ({"type": "not_regex", "pattern": "zzz"}, True),
    ({"type": "not_regex", "pattern": "see"}, False),
    ({"type": "json", "required": {"n": "str", "ok": "bool"}, "equals": {"n": 1000, "s": "a B"}}, True),
    ({"type": "json", "required": {"n": "int"}}, False),
    ({"type": "json", "required": {"n": "str"}, "exact_keys": True}, False),
    ({"type": "python_tests", "code": "assert f() == 1"}, True),
    ({"type": "python_tests", "code": "assert f() == 2"}, False),
    ({"type": "python_tests", "code": "", "target": "turn:9"}, False),
    ({"type": "shell", "cmd": PY + '"print(5)"', "pattern": "5"}, True),
    ({"type": "shell", "cmd": PY + '"exit(3)"', "expect_exit": 3}, True),
    ({"type": "shell", "cmd": PY + '"exit(3)"'}, False),
    ({"type": "shell", "cmd": "x", "cwd": "{workspace}/none"}, False),
    ({"type": "file_exists", "glob": "*.txt"}, True),
    ({"type": "file_exists", "glob": "*.txt", "min_count": 2}, False),
    ({"type": "tool_call", "name": "weather", "args": {"city": "kyiv"}}, True),
    ({"type": "tool_call", "name": "weather", "min_count": 0, "max_count": 0}, False),
    ({"type": "word_count", "max": 5}, False),
    ({"type": "word_count", "min": 5}, True),
    ({"type": "url_count", "min": 2}, True),
    ({"type": "url_count", "min": 3}, False),
    ({"type": "bogus"}, False),
])
def test_checks(tmp_path, check, passed):
    ws = tmp_path / "workspace"
    ws.mkdir()
    (ws / "a.txt").write_text("a note", encoding="utf-8")
    res = DriverResult(answer=REPLY, answers=["first " + CODE, REPLY], tool_calls=CALLS)
    if check["type"] == "python_tests":
        check = {"target": "turn:1", **check}
    out = run_check(1, check, res, tmp_path, ws)
    assert out["passed"] is passed, out


def test_every_check_type_is_tested():
    marks = [m for m in test_checks.pytestmark if m.name == "parametrize"]
    tested = {(params[0]["type"], params[1]) for params in marks[0].args[1]}
    assert {(t, p) for t in CHECK_TYPES for p in (True, False)} <= tested


def test_run_checks_writes_results(tmp_path):
    run_checks([{"type": "regex", "pattern": "a", "label": "has a"}], DriverResult(answer="a"), tmp_path, tmp_path,
               lambda _m: None)
    assert json.loads((tmp_path / "checks.json").read_text(encoding="utf-8")) == [
        {"index": 1, "type": "regex", "name": "has a", "passed": True, "detail": "1 match(es)"}]


def test_workspace_skips_dependencies(write, tmp_path):
    for name in ("src/a.py", "node_modules/x/b.js", "dist/index.html", "logo.png"):
        write(name, "1\n2\n")
    assert [p.name for p in find_files(tmp_path, "**/*.*")] == ["logo.png", "a.py"]
    assert [p.name for p in find_files(tmp_path, "dist/*.html")] == ["index.html"]
    assert scan_workspace(tmp_path) == {"files": 1, "lines": 2, "lines_by_ext": {".py": 2}}
    assert "node_modules" not in list_files(tmp_path)


VERDICT = {"score": 7, "pass": True, "summary": "ok", "strengths": ["s"], "issues": []}
RUN = JudgedRun(title="T", mode="mcp", prompt="p", rubric="r", expected="42")


def fake_judge(write, tmp_path, output, code=0):
    """A judge command that prints `output`."""
    write("out.txt", output)
    write("judge.py", f"import sys, pathlib\nsys.stdin.read()\nprint(pathlib.Path({str(tmp_path / 'out.txt')!r}).read_text())\nsys.exit({code})")
    if sys.platform == "win32":
        return Judge(str(write("judge.cmd", f'@"{sys.executable}" "{tmp_path / "judge.py"}"\n')))
    script = write("judge.sh", f'#!/bin/sh\nexec "{sys.executable}" "{tmp_path / "judge.py"}"\n')
    script.chmod(0o755)
    return Judge(str(script))


def test_judge_verdict(write, tmp_path):
    judge = fake_judge(write, tmp_path, json.dumps({"structured_output": VERDICT}))
    q = judge.review(tmp_path, RUN, lambda _m: None)
    assert q["score"] == 7 and q["status"] == "judged"
    assert "7/10" in (tmp_path / "quality.md").read_text(encoding="utf-8")


def test_judge_falls_back_to_manual(write, tmp_path):
    q = fake_judge(write, tmp_path, "no json", code=1).review(tmp_path, RUN, lambda _m: None)
    assert (q["score"], q["status"]) == (None, "judge-failed")
    assert "Manual quality review" in (tmp_path / "quality.md").read_text(encoding="utf-8")
    assert Judge("no-such-command-ab").review(tmp_path, RUN, lambda _m: None)["status"] == "judge-unavailable"
    assert Judge(enabled=False).review(tmp_path, RUN)["status"] == "manual"


def test_parse_verdict_from_text():
    assert parse_verdict(json.dumps({"result": f"Here:\n```json\n{json.dumps(VERDICT)}\n```"})) == VERDICT
    assert parse_verdict("[]") is None and parse_verdict('{"result": "none"}') is None


def test_judge_prompt(tmp_path):
    prompt = build_prompt(tmp_path, RUN)
    assert "<expected>\n42\n</expected>" in prompt and "on the web" not in prompt
