import json

import pytest

from cli import main
from conftest import ROOT
from core.generators import needle_haystack
from reporting import chatlog

PLANS, CONNECTIONS = ROOT / "benchmarks/plans", ROOT / "benchmarks/connections"


def test_session_end_to_end(write, llm, tmp_path, capsys):
    """The whole path: CLI -> proxy -> fake LLM -> checks -> reports -> judging later."""
    llm.json({"status": "ok"})  # health
    llm.json({"data": [{"id": "m", "max_context_length": 1000}]})  # models
    for _ in range(2):
        llm.sse({"choices": [{"delta": {"content": "Paris"}}]},
                {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 1}})
    write("t.md", "---\nid: cap\n---\n## Prompt\nCapital?\n## Checks\n[{\"type\": \"regex\", \"pattern\": \"paris\"}]")
    plan = write("p.json", {"mode": "mcp", "tests": ["t.md"]})
    conn = write("c.json", {"mode": "mcp", "health_url": llm.url + "/health",
                            "api": {"base_url": llm.url + "/v1", "model": "m", "api_key": "sk-secret"}})
    out = tmp_path / "results"
    assert main(["mcp", "-c", str(conn), "-p", str(plan), "-l", "my label", "--repeat", "2", "--judge", "none",
                 "--out", str(out)]) == 0
    session = next(out.iterdir())
    assert session.name.startswith("my-label_mcp_")
    assert sorted(p.name for p in session.iterdir()) == ["01_cap_r1", "02_cap_r2", "session.json", "summary.csv",
                                                         "summary.json", "summary.md"]
    data = json.loads((session / "summary.json").read_text(encoding="utf-8"))
    assert (data["session"]["status"], data["session"]["model_id"]) == ("completed", "m")
    assert (data["aggregate"]["runs_ok"], data["aggregate"]["checks_pass_rate_pct"]) == (2, 100)
    assert data["runs"][0]["context_tokens_peak"] == 10 and data["runs"][0]["quality_status"] == "manual"
    assert {p.name for p in (session / "01_cap_r1").iterdir()} >= {
        "prompt.md", "run.json", "answer.md", "chat_log.md", "conversation.jsonl", "checks.json", "metrics.json",
        "quality.json", "quality.md", "workspace"}
    for f in session.rglob("*.*"):
        assert b"sk-secret" not in f.read_bytes(), f

    assert main(["judge", str(session), "--judge-cmd", "no-such-command-ab"]) == 0
    data = json.loads((session / "summary.json").read_text(encoding="utf-8"))
    assert data["runs"][0]["quality_status"] == "judge-unavailable"


def test_dry_run_creates_nothing(tmp_path, capsys):
    args = ["acp", "-c", str(CONNECTIONS / "acp_opencode.json"), "-p", str(PLANS / "acp_default.json"), "-l", "x",
            "--judge", "none", "--dry-run", "--out", str(tmp_path / "r")]
    assert main(args) == 0
    assert "05_django-fullstack" in capsys.readouterr().out and not (tmp_path / "r").exists()


def test_cli_errors(capsys):
    mcp = str(CONNECTIONS / "mcp_strata_openai.json")
    assert main(["acp", "-c", mcp, "-p", str(PLANS / "acp_quick.json"), "-l", "x"]) == 2
    assert main(["mcp", "-c", mcp, "-p", str(PLANS / "mcp_quick.json"), "-l", "x", "--dry-run", "--param", "bad"]) == 2
    assert "use it with the 'mcp' command" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["--version"])


def test_haystack_is_deterministic():
    text = needle_haystack(1000, ["NEEDLE"], 0.5, seed=3)
    assert text == needle_haystack(1000, ["NEEDLE"], 0.5, seed=3) and text.count("NEEDLE") == 1
    assert 0.4 < text.index("NEEDLE") / len(text) < 0.6 and 5000 < len(text) < 6000


def test_chat_log_shows_only_new_messages():
    def rec(seq, messages):
        return {"kind": "openai", "seq": seq, "started_at": 0, "status": 200, "metrics": {}, "request": {"messages": messages},
                "response": {"text": f"reply{seq}"}}

    first = [{"role": "system", "content": "sys"}, {"role": "user", "content": "question-1"}]
    second = [*first, {"role": "assistant", "content": "reply1"}, {"role": "user", "content": "question-2"}]
    log = chatlog.render([rec(1, first), rec(2, second), rec(3, [first[0], {"role": "user", "content": "other"}])], "t")
    assert log.count("question-1") == 1 and log.count("question-2") == 1
    assert log.count("new thread") == 2 and "context changed" in log
