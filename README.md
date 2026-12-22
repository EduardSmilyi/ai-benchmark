# AI Benchmark

Benchmark harness for local LLM setups. It runs a **test plan** (JSON) made of **tasks** (Markdown) against one **connection** (JSONC). It meters every LLM request and writes a results folder for each session, with the full conversation, the code the model produced, speed and token metrics, and a quality score.

Two modes:

| mode | what is tested | how |
|---|---|---|
| `mcp` | the **bare model** over its HTTP API (OpenAI or Anthropic format) | direct chat requests: single and multi-turn, tools, images, long context |
| `acp` | the model **driven by an agent** | `opencode acp` (Agent Client Protocol), Claude Code in print mode (`claude-local` for the local model, `claude` for Anthropic's models), or `opencode run` |

It needs Python 3.11+ and no Python packages. Plans and drivers use external tools where needed: `claude` (the judge and the `claude-cli` driver), `claude-local` (the local-agent plugin's launcher, for `acp_claude_local.jsonc`), `opencode` (the `acp` and `opencode-run` drivers), and the .NET SDK, Node.js and Python for the build checks of the agent tasks.

## Project layout

```
src/                     source root; start with `python src`
  cli.py                 command line
  config/                connection, plan and task files: loading and validation
  core/                  sessions, re-judging, generated prompts, workspace scanning
  llm/                   metering proxy, response parsing, speed metrics
  drivers/               bare model API, ACP agents, Claude Code, opencode run
  quality/               automatic checks and the judge
  reporting/             chat logs and session summaries
benchmarks/
  connections/           how to reach a model or agent
  plans/                 which tasks to run
  tasks/mcp, tasks/acp/  the tasks, one Markdown file each
tests/                   unit tests of the harness (no LLM needed)
results/                 one folder per session (not in git)
.run/                    shared PyCharm run configurations
```

## Quick start

```powershell
# bare model, 3 quick tests
python src mcp -c benchmarks/connections/mcp_strata_openai.jsonc -p benchmarks/plans/mcp_quick.json -l qwen4

# all bare-model tests, judged by Claude Code
python src mcp -c benchmarks/connections/mcp_strata_openai.jsonc -p benchmarks/plans/mcp_default.json -l qwen4 --judge claude

# agent tests with opencode (ACP) or Claude Code on the local model
python src acp -c benchmarks/connections/acp_opencode.jsonc     -p benchmarks/plans/acp_default.json -l qwen4-opencode
python src acp -c benchmarks/connections/acp_claude_local.jsonc -p benchmarks/plans/acp_default.json -l qwen4-claude --only it-question,web-research

# the same tests with Claude Code on Anthropic's models, as a baseline (uses your Claude plan)
python src acp -c benchmarks/connections/acp_claude.jsonc -p benchmarks/plans/acp_default.json -l claude-sonnet --agent-model sonnet

python src list -p benchmarks/plans/acp_default.json                      # what is in a plan
python src mcp ... --dry-run                                       # validate files, show what would run
python src judge results/qwen4_mcp_2026-12-16_16-13-47 [--force]   # (re)score a session later
```

Common options: `--only id,tag`, `--repeat N`, `--timeout-min M`, `--judge auto|claude|none`, `--judge-model opus`, `--out DIR`, `--save-raw` (also keep raw HTTP streams).
`mcp` only: `--temperature`, `--max-tokens`, `--reasoning-effort`, `--no-stream`, `--param key=json`.
`acp` only: `--max-turns`, `--agent-model`, `--no-proxy`.

## Development in PyCharm

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install --group dev
.venv\Scripts\python -m pytest
```

Open the repository folder and select `.venv` as the project interpreter. `src` is marked as the source root, `tests` as the test root, and `results` is excluded from indexing. The run configurations (Unit tests, List plan, MCP quick/full, ACP quick/full) appear in the Run menu. The MCP and ACP ones need the LLM server running.

To add a check type, write a function in `src/quality/checks.py` and add it to `CHECK_TYPES`. To add an agent driver, subclass `AgentDriver` or `OneShotDriver` from `src/drivers/base.py`, add it to `AGENT_DRIVERS` in `src/drivers/__init__.py`, and allow its name in `src/config/connection.py`.

## How metering works

Each session starts a small **reverse proxy** on `127.0.0.1:<random port>`. The API client, or the agent, is pointed at it:
- `mcp`: always.
- `acp`: through the connection's `redirect` block (an env var such as `ANTHROPIC_BASE_URL` or `OPENCODE_CONFIG_CONTENT`).

The proxy relays requests and SSE streams unchanged and records each request:
- timing: time to first token and generation time
- usage: prompt, output, cached and reasoning tokens
- the server's own `timings` block when it sends one (llama.cpp / llama-swap / Strata do): `prompt_per_second`, `predicted_per_second`, speculative-decoding acceptance

Server-reported speeds win over the proxy's clock. Auth headers are never logged.

With `--no-proxy` or `"proxy": false`, token totals come from the agent's own report and per-request speeds are unavailable.

## Results

Folders are never deleted by the tool; clean them up yourself.

```
results/<label>_<mode>_<YYYY-MM-DD_HH-MM-SS>/
  session.json                 CLI args, connection (secrets redacted), plan, model info, host
  summary.md|json|csv          table of all runs + session totals (rewritten after every run)
  01_<test-id>/                one folder per run (_r2, _r3 … with --repeat)
    prompt.md                  the exact task
    chat_log.md                readable full LLM conversation (new messages per request, reasoning, tool calls)
    conversation.jsonl         raw request/response per LLM call, with timing and usage
    agent_events.jsonl         acp: raw agent stream (ACP updates / stream-json / opencode JSON)
    agent_command.json         acp: the command line used
    answer.md | final_reply.md mcp: model replies | acp: agent's last chat message
    workspace/                 the implementation (acp) or code blocks from the replies (mcp)
    checks.json, checks/*.log  automatic check results and build/test logs
    quality.json, quality.md   judge verdict, or a template for manual review
    metrics.json               all metrics of the run
    stderr.log                 acp: agent stderr
```

### Metrics (per run, plus session totals)

| metric | meaning |
|---|---|
| `wall_time_s` | implementation time (whole run) |
| `read_speed_tps_avg/max` | prompt processing speed, tokens/s (uncached prompt tokens) |
| `gen_speed_tps_avg/max` | generation speed, tokens/s |
| `ttft_s_avg/max` | time to first token |
| `context_tokens_peak`, `context_used_pct` | largest prompt+output in one request, and as % of the context window |
| `input/output/cached/reasoning_tokens_total`, `reasoning_share_pct` | token totals; share of output spent on reasoning |
| `llm_requests`, `llm_requests_failed`, `agent_turns` | request counts; agent turns where the agent reports them |
| `tool_calls_total`, `tool_calls_by_agent`, `tool_errors` | tool use and failed tool calls |
| `checks_passed/total` | automatic checks (builds, unit tests, regex, JSON, tool calls …) |
| `quality_score` (0–10), `quality_pass` | Claude Code judge, or `null` for manual review |
| `files`, `lines`, `lines_by_ext` | size of what was produced (dependency/build folders excluded) |
| `output_tps_wall`, `draft_accept_pct`, `exit_code`, `status` | output per wall second, speculative decoding acceptance, agent exit, ok/error/timeout |

### Quality

`--judge claude` (the default when `claude` is on PATH) runs the real Claude Code, not the local model, read-only in the run folder. It sees the task, the rubric, the reply and the conversation, inspects the workspace, and returns a score from 0 to 10 with strengths and issues. Web tools are added for tests that set `judge_tools`.

`--judge none` leaves `quality.md` as a template to fill in by hand. You can score later with `python src judge <session>`.

## Connection files

Connection files are JSONC (`.jsonc`: JSON with `//` and `/* */` comments and trailing commas); `"mode"` selects the schema. An old `.json` path, or a name without extension, still finds the `.jsonc` file.

```jsonc
// mcp: bare model
{ "mode": "mcp", "name": "my-model",
  "api": { "format": "openai",                       // or "anthropic"
           "base_url": "http://127.0.0.1:8080/v1",
           "model": "model-id",
           "api_key_env": "MY_KEY",                  // or "api_key", or "api_key_from_env_file": {"file", "key"}
           "headers": {}, "params": { "temperature": 0.3, "max_tokens": 16384 } },
  "health_url": "http://127.0.0.1:8080/health",
  "context_window": 262144 }                         // optional; otherwise read from /v1/models

// acp: agent
{ "mode": "acp", "name": "my-agent",
  "agent": { "driver": "acp",                        // acp | claude-cli | opencode-run
             "command": ["opencode", "acp"], "args": [],
             "env": {}, "env_file": "path/to/KEY=VALUE file", "unset_env": [],
             "paths": { "name": "glob/path" },       // usable as {name}
             "upstream_base_url": "http://127.0.0.1:8080",
             "redirect": { "env": { "VAR": "{proxy_url}" }, "args": [] },
             "model": "optional", "session_mode": "optional (ACP)" },
  "health_url": "...", "proxy": true }
```

Placeholders: `{proxy_url}`, `{upstream_url}`, `{workspace}`, `{run_dir}`, `{model}`, `{env:NAME}`.

The included connections target the Strata server on port 8080, except `acp_claude.jsonc`:
- `mcp_strata_openai.jsonc` and `mcp_strata_anthropic.jsonc`: the bare model.
- `acp_opencode.jsonc`: opencode over ACP.
- `acp_opencode_run.jsonc`: `opencode run`.
- `acp_claude_local.jsonc`: Claude Code on the local model, started with the `claude` command.
- `acp_claude.jsonc`: Claude Code on Anthropic's models, started with `claude` and your normal login. Pick a model with `--agent-model opus` or `"model"`; otherwise it is your account's default.

Both Claude Code connections run with `bypassPermissions` so the agent can build and test without prompts. The agent works in the run's workspace folder, but the commands it runs are not sandboxed.

API keys are read from an env var or from the local-agent plugin's env file. They never appear in the results.

## Test plans

```jsonc
{ "name": "my-plan", "mode": "mcp", "description": "...",
  "defaults": { "timeout_min": 15 },
  "tests": [ "../tasks/mcp/01_knowledge.md",
             { "file": "../tasks/mcp/06_long_context.md", "id": "long-context-128k",
               "timeout_min": 40, "repeat": 2, "enabled": true,
               "params": { "temperature": 0 }, "vars": { "context_tokens": 128000 } } ] }
```

Priority, lowest first: plan `defaults`, the test's front matter, the plan entry, then CLI flags.

## Task files

```markdown
---
id: my-test
title: Human readable title
timeout_min: 30
tags: [quick, code]
judge_tools: Read,Grep,Glob,WebSearch,WebFetch   # optional
generator: needle                                # optional: builds {haystack}; context_tokens, needle_depth, needles, seed
---
## System        (mcp, optional)
## Prompt        first user message; {vars} are substituted
## Turn 2        (mcp, optional) more user turns
## Tools         (mcp, optional) ```json {"tools": [...OpenAI tools...], "results": {"tool_name": <mock result>}} ```
## Image         (mcp, optional) image paths relative to the file
## Expected      (optional) reference answer for the judge
## Rubric        how the judge should score
## Checks        ```json [ {"type": "...", "label": "..."} ] ```
```

Check types: `regex`, `not_regex`, `json` (required keys and types, `equals`, `exact_keys`), `python_tests` (runs hidden tests against the last Python block of the reply), `shell` (build or test commands in the workspace; `{venv_python}`, `{python}`), `file_exists`, `tool_call` (`min_count`/`max_count`), `word_count`, `url_count`. Targets: `answer`, `all`, `turn:N`, `file:<glob>`, combined with `+`.

### Included tests

**mcp** (`benchmarks/plans/mcp_default.json`, `mcp_quick.json`): knowledge, math reasoning, Python coding with hidden tests, strict JSON extraction, tool calling, needle-in-haystack at 32k and 128k, multi-turn memory, summarization under limits, multilingual (EN/UK/PL), hallucination calibration, vision.

**acp** (`benchmarks/plans/acp_default.json`, `acp_quick.json`): scripted IT question, web research with sources, C# algorithmic CLI (`dotnet build`/`dotnet test`), Astro portfolio for Eduard Smilyi (`npm run build`), Django + SQLite full-stack app with animations (`manage.py check/migrate/test`). The three coding tasks must also leave a `test.bat` (build and test, run by the checks) and a `run.bat` (start the result: the C# CLI on its samples, the site preview, the Django server) in their workspace.

Notes:
- Claude Code's built-in `WebSearch` is a server-side Anthropic tool, so on a local model the agent has to rely on `WebFetch`. opencode has its own web fetch tool.
- The C# test needs the .NET SDK on PATH, the Astro test Node.js, and the Django test Python. Without them, the build checks fail.
