import json
import sys
import time

import pytest

from config.connection import load_connection
from conftest import ROOT
from drivers import create_driver
from drivers.acp import _label
from drivers.process import build_env

FAKES = ROOT / "tests" / "fakes"
TOOLS = dict(tools=[{"name": "weather", "parameters": {"type": "object"}}],
             tool_results={"weather": {"by_args": [{"match": {"city": "kyiv"}, "result": {"t": 5}}], "default": "?"}})


def api_driver(write, url, fmt):
    return create_driver(load_connection(write("c.json", {"mode": "mcp", "api": {
        "format": fmt, "base_url": url + "/v1", "model": "m", "api_key": "k", "params": {"temperature": 0.3}}})))


def test_openai_tool_loop_and_turns(write, llm, make_task, make_ctx):
    llm.sse({"choices": [{"delta": {"tool_calls": [
        {"index": 0, "id": "c1", "function": {"name": "weather", "arguments": '{"city": "Kyiv"}'}}]}}]})
    llm.sse({"choices": [{"delta": {"content": "5 degrees\n```python\nx = 1\n```"}}]})
    llm.sse({"choices": [{"delta": {"content": "bye"}}]})
    ctx = make_ctx(params={"top_p": 0.9})
    res = api_driver(write, llm.url, "openai").run(make_task("Weather?", system="Be brief", turns=["Thanks"], **TOOLS), ctx)
    assert (res.status, res.answers[1], res.agent_turns, res.tool_errors) == ("ok", "bye", 2, 0)
    assert res.tool_calls == [{"name": "weather", "input": {"city": "Kyiv"}, "turn": 1}]
    first, second, third = (r["body"] for r in llm.requests)
    assert first["messages"][0] == {"role": "system", "content": "Be brief"}
    assert (first["temperature"], first["top_p"], first["stream_options"]) == (0.3, 0.9, {"include_usage": True})
    assert second["messages"][-1] == {"role": "tool", "tool_call_id": "c1", "name": "weather", "content": '{"t": 5}'}
    assert [m["role"] for m in third["messages"]] == ["system", "user", "assistant", "tool", "assistant", "user"]
    assert (ctx.workspace / "turn1_block1.py").read_text() == "x = 1\n"


def test_anthropic_tool_loop(write, llm, make_task, make_ctx):
    image = ROOT / "benchmarks/tasks/mcp/assets/shapes.png"
    llm.json({"content": [{"type": "text", "text": "Looking"}, {"type": "tool_use", "id": "t1", "name": "weather", "input": {}}]})
    llm.json({"content": [{"type": "text", "text": "unknown"}]})
    res = api_driver(write, llm.url, "anthropic").run(make_task(system="S", images=[image], **TOOLS),
                                                      make_ctx(params={"stream": False}))
    assert (res.status, res.answer) == ("ok", "unknown")
    first, second = llm.requests
    assert first["path"] == "/v1/messages" and first["headers"]["X-Api-Key"] == "k"
    assert (first["body"]["system"], first["body"]["max_tokens"], first["body"]["stream"]) == ("S", 8192, False)
    assert first["body"]["messages"][0]["content"][0]["source"]["media_type"] == "image/png"
    assert second["body"]["messages"][1]["content"][1] == {"type": "tool_use", "id": "t1", "name": "weather", "input": {}}
    assert second["body"]["messages"][2]["content"] == [{"type": "tool_result", "tool_use_id": "t1", "content": '"?"'}]


def test_api_errors_do_not_raise(write, llm, make_task, make_ctx):
    llm.json({"error": "overloaded"}, status=503)
    res = api_driver(write, llm.url, "openai").run(make_task(), make_ctx())
    assert res.status == "error" and "503" in res.error and "overloaded" in res.error
    assert api_driver(write, llm.url, "openai").run(make_task(), make_ctx(timeout_s=0)).status == "timeout"


def test_acp_agent(agent_connection, make_task, make_ctx):
    logged = []
    ctx = make_ctx(log=logged.append)
    res = create_driver(agent_connection("acp", [sys.executable, str(FAKES / "acp_agent.py"), "ok"])).run(make_task(), ctx)
    assert (res.status, res.error, res.exit_code) == ("ok", None, 0)
    assert json.loads(res.answer) == ["yes", "two\n", True]
    assert (ctx.workspace / "sub/a.txt").exists() and not (ctx.run_dir / "evil.txt").exists()
    assert res.tool_errors == 1 and res.tool_calls[0]["exit"] == 1
    assert (res.tool_calls[0]["name"], res.tool_calls[0]["title"]) == ("execute", "bash")
    assert "dotnet test" in logged[0]
    assert res.agent_usage["input_tokens_total"] == 5
    assert (ctx.run_dir / "agent_events.jsonl").stat().st_size and (ctx.run_dir / "agent_command.json").exists()


def test_acp_timeout_and_crash(agent_connection, make_task, make_ctx):
    def run(mode, timeout):
        conn = agent_connection("acp", [sys.executable, str(FAKES / "acp_agent.py"), mode])
        return create_driver(conn).run(make_task(), make_ctx(timeout_s=timeout))

    assert run("hang", 1).status == "timeout"
    crashed = run("crash", 20)
    assert crashed.status == "error" and "code 7" in crashed.error


@pytest.mark.parametrize("driver, kind, answer, tokens, turns", [
    ("claude-cli", "claude", "got: Do it", 5, 2), ("opencode-run", "opencode", "done", 6, 1)])
def test_one_shot_agents(agent_connection, make_task, make_ctx, driver, kind, answer, tokens, turns):
    conn = agent_connection(driver, [sys.executable, str(FAKES / "cli_agent.py"), kind])
    res = create_driver(conn).run(make_task(), make_ctx())
    assert (res.status, res.answer, res.agent_turns, res.tool_errors) == ("ok", answer, turns, 1)
    assert res.agent_usage["input_tokens_total"] == tokens
    assert res.tool_calls[0]["input"] == {"command": "ls"}


def test_one_shot_timeout(agent_connection, make_task, make_ctx):
    t0 = time.monotonic()
    conn = agent_connection("opencode-run", [sys.executable, str(FAKES / "cli_agent.py"), "hang"])
    assert create_driver(conn).run(make_task(), make_ctx(timeout_s=1)).status == "timeout"
    assert time.monotonic() - t0 < 30


def test_agent_environment(agent_connection, make_ctx, monkeypatch):
    monkeypatch.setenv("AB_DROP", "1")
    conn = agent_connection("acp", ["x"], unset_env=["AB_DROP"], env={"WS": "{workspace}"},
                            redirect={"env": {"CFG": {"url": "{proxy_url}/v1"}}})
    env, _ = build_env(conn, make_ctx(proxy_url="http://p"))
    assert "AB_DROP" not in env and env["WS"].endswith("workspace")
    assert json.loads(env["CFG"]) == {"url": "http://p/v1"}
    assert "CFG" not in build_env(conn, make_ctx())[0]


def test_tool_label():
    assert _label("edit", {"filePath": "a.cs"}) == "edit a.cs"
    assert _label("dotnet build", {"command": "dotnet build -c Release"}) == "dotnet build -c Release"
