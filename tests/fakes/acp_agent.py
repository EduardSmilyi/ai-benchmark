"""A tiny ACP agent. argv[1] picks the behaviour: ok | hang | crash."""

import json
import sys
import time

MODE = sys.argv[1]


def send(**msg):
    print(json.dumps({"jsonrpc": "2.0", **msg}), flush=True)


def update(**data):
    send(method="session/update", params={"update": data})


def ask(method, params):
    """Request to the client; returns its reply."""
    send(id=f"agent-{method}", method=method, params=params)
    return json.loads(sys.stdin.readline())


for line in sys.stdin:
    msg = json.loads(line)
    method = msg["method"]
    if method == "initialize":
        send(id=msg["id"], result={"agentInfo": {"name": "fake"}})
    elif method == "session/new":
        send(id=msg["id"], result={"sessionId": "s1"})
    elif method == "session/prompt":
        if MODE == "crash":
            sys.exit(7)
        if MODE == "hang":
            time.sleep(60)
        permission = ask("session/request_permission", {"options": [
            {"optionId": "no", "kind": "reject_once"}, {"optionId": "yes", "kind": "allow_once"}]})
        ask("fs/write_text_file", {"path": "sub/a.txt", "content": "one\ntwo\nthree\n"})
        part = ask("fs/read_text_file", {"path": "sub/a.txt", "line": 2, "limit": 1})
        outside = ask("fs/write_text_file", {"path": "../evil.txt", "content": "x"})
        update(sessionUpdate="tool_call", toolCallId="1", title="bash", kind="execute", status="pending")
        update(sessionUpdate="tool_call_update", toolCallId="1", status="completed", rawInput={"command": "dotnet test"},
               rawOutput={"metadata": {"exit": 1}})
        update(sessionUpdate="agent_message_chunk", content={"type": "text", "text": json.dumps(
            [permission["result"]["outcome"]["optionId"], part["result"]["content"], "error" in outside])})
        send(id=msg["id"], result={"stopReason": "end_turn", "usage": {"inputTokens": 5, "outputTokens": 2}})
