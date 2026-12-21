import json

import pytest

from config.connection import load_connection
from config.jsonc import find_jsonc, load_json, strip_json_comments
from config.plan import build_tasks, load_plan
from config.task import apply_settings, parse_task_file, render
from config.values import ConfigError, read_env_file, redact, resolve_glob_path, substitute
from conftest import ROOT

TASK = """---
id: demo
title: Demo: task
timeout_min: 12.5
tags: [quick, code]
city: Kyiv
---
## Prompt
Hello {city}, {unknown}

## Turn 3
third
## Turn 2
second
## Some notes
ignored
## Tools
```json
{"tools": [{"name": "f"}], "results": {"f": 1}}
```
## Checks
```json
[{"type": "regex", "pattern": "x"}]
```
"""


def test_jsonc_strips_comments_but_not_strings():
    text = '{ // c\n "url": "http://x//y", /* z */ "s": "a,] \\" // no", "l": [1, 2, ], }'
    assert json.loads(strip_json_comments(text)) == {"url": "http://x//y", "s": 'a,] " // no', "l": [1, 2]}


def test_load_json_errors(write, tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_json(tmp_path / "none.json")
    with pytest.raises(ConfigError, match="invalid JSON"):
        load_json(write("bad.json", "{"))


def test_substitute(monkeypatch):
    monkeypatch.setenv("AB_TEST", "env")
    assert substitute({"a": ["{x}/{env:AB_TEST}", "{nope}", 3]}, {"x": "1"}) == {"a": ["1/env", "{nope}", 3]}


def test_redact():
    raw = {"api_key": "abc", "api_key_env": "NAME", "headers": {"Authorization": "Bearer q"}, "args": ["sk-123", "ok"],
           "max_tokens": 5}
    assert redact(raw) == {"api_key": "***", "api_key_env": "NAME", "headers": {"Authorization": "***"},
                           "args": ["***", "ok"], "max_tokens": 5}
    assert raw["api_key"] == "abc"


def test_env_file_and_glob(write, tmp_path):
    write("agent-1/env", "# c\nA=1\n  B=x=y\nEMPTY=\nnot a line\n")
    path = resolve_glob_path("agent-*/env", tmp_path)
    assert read_env_file(path) == {"A": "1", "B": "x=y", "EMPTY": ""}
    with pytest.raises(ConfigError):
        resolve_glob_path("other-*/env", tmp_path)


def test_connection_api_key_sources(write, monkeypatch):
    write("env", "TOKEN=from-file\n")
    data = {"mode": "mcp", "api": {"base_url": "http://h:1/v1", "model": "m", "api_key_env": "AB_KEY",
                                   "api_key_from_env_file": {"file": "env", "key": "TOKEN"}}}
    monkeypatch.delenv("AB_KEY", raising=False)
    assert load_connection(write("c.json", data)).api_key == "from-file"
    monkeypatch.setenv("AB_KEY", "from-env")
    conn = load_connection(write("c.json", data))
    assert conn.api_key == "from-env"
    assert (conn.upstream_url, conn.models_url, conn.proxy) == ("http://h:1", "http://h:1/v1/models", True)


@pytest.mark.parametrize("data, message", [
    ({"mode": "x"}, "'mode'"),
    ({"mode": "mcp"}, "'api' object"),
    ({"mode": "mcp", "api": {"model": "m"}}, "base_url"),
    ({"mode": "mcp", "api": {"format": "x"}}, "api.format"),
    ({"mode": "acp", "agent": {"driver": "x"}}, "agent.driver"),
    ({"mode": "acp", "agent": {"driver": "acp", "command": "opencode"}}, "agent.command"),
    ({"mode": "acp", "agent": {"driver": "acp", "command": ["a"]}}, "upstream_base_url"),
])
def test_connection_validation(write, data, message):
    with pytest.raises(ConfigError, match=message):
        load_connection(write("c.json", data))


def test_parse_task(write):
    t = parse_task_file(write("t.md", TASK))
    assert (t.id, t.title, t.tags, t.turns) == ("demo", "Demo: task", ["quick", "code"], ["second", "third"])
    assert t.tools == [{"name": "f"}] and t.tool_results == {"f": 1} and t.checks[0]["type"] == "regex"
    apply_settings(t, {})
    assert render(t.prompt, t) == "Hello Kyiv, {unknown}"


def test_settings_priority(write):
    path = write("t.md", TASK)
    assert apply_settings(parse_task_file(path), {"timeout_min": 1, "repeat": 4}).timeout_min == 12.5
    t = apply_settings(parse_task_file(path), {"repeat": 4}, {"timeout_min": 20, "vars": {"city": "Lviv"}}, {"repeat": 2})
    assert (t.timeout_min, t.repeat, t.vars["city"]) == (20, 2, "Lviv")


def test_plan_selection(write):
    write("a.md", TASK)
    write("b.md", "---\nid: b\nenabled: false\n---\n## Prompt\nx")
    plan = load_plan(write("p.json", {"mode": "mcp", "tests": ["a.md", {"file": "b.md"}]}))
    assert [t.id for t in build_tasks(plan)] == ["demo"]
    assert [t.id for t in build_tasks(plan, only=["b"])] == ["b"]
    assert [t.id for t in build_tasks(plan, only=["quick"])] == ["demo"]
    with pytest.raises(ConfigError, match="no test with"):
        build_tasks(plan, only=["zzz"])
    twice = load_plan(write("p.json", {"mode": "mcp", "tests": ["a.md", "a.md"]}))
    with pytest.raises(ConfigError, match="Duplicate"):
        build_tasks(twice)


@pytest.mark.parametrize("path", sorted((ROOT / "benchmarks/plans").glob("*.json")), ids=lambda p: p.stem)
def test_bundled_plans_load(path):
    for t in build_tasks(load_plan(path)):
        assert t.rubric and t.checks
        assert all(image.is_file() for image in t.images)


CONNECTION_FILES = sorted((ROOT / "benchmarks/connections").glob("*.json*"))


def test_connection_files_are_jsonc():
    assert CONNECTION_FILES and all(p.suffix == ".jsonc" for p in CONNECTION_FILES)


@pytest.mark.parametrize("path", CONNECTION_FILES, ids=lambda p: p.stem)
def test_bundled_connections_load(path):
    assert path.name.startswith(load_connection(path).mode)


def test_find_jsonc_falls_back_to_renamed_file(tmp_path):
    new = tmp_path / "c.jsonc"
    new.write_text('// comment\n{"mode": "mcp", "api": {"format": "openai", "base_url": "http://x/v1", "model": "m",}}',
                   encoding="utf-8")
    assert find_jsonc(tmp_path / "c.json") == new
    assert find_jsonc(tmp_path / "c") == new
    assert find_jsonc(new) == new
    assert load_connection(tmp_path / "c.json").path == new.resolve()
    (tmp_path / "d.json").write_text("{}", encoding="utf-8")
    assert find_jsonc(tmp_path / "d") == tmp_path / "d.json"
    assert find_jsonc(tmp_path / "missing.json") == tmp_path / "missing.json"
