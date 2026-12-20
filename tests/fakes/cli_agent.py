"""Fake one-shot agents: prints the event lines of `claude -p` or `opencode run`. argv[1]: claude | opencode | hang."""

import json
import sys
import time


def emit(**event):
    print(json.dumps(event), flush=True)


if sys.argv[1] == "claude":
    prompt = sys.stdin.read()
    print("not json")
    emit(type="system", subtype="init", model="m")
    emit(type="assistant", message={"content": [{"type": "tool_use", "id": "1", "name": "Bash", "input": {"command": "ls"}}]})
    emit(type="user", message={"content": [{"type": "tool_result", "tool_use_id": "1", "is_error": True}]})
    emit(type="result", subtype="success", result=f"got: {prompt.splitlines()[0]}", num_turns=2,
         usage={"input_tokens": 1, "cache_read_input_tokens": 4, "output_tokens": 3})
elif sys.argv[1] == "opencode":
    emit(type="tool_use", part={"type": "tool", "callID": "1", "tool": "bash",
                                "state": {"status": "error", "input": {"command": "ls"}}})
    emit(type="text", part={"type": "text", "text": "done"})
    emit(type="step_finish", part={"type": "step-finish", "tokens": {"input": 2, "output": 3, "cache": {"read": 4}}})
else:
    time.sleep(60)
