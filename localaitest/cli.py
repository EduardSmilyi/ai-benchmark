"""Command line interface."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from . import __version__
from .config import ConfigError, load_connection, load_plan
from .judge import claude_available

EPILOG = """examples:
  python -m localaitest mcp --connection connections/mcp_strata_openai.json --plan testplans/mcp_quick.json --label qwen4
  python -m localaitest acp --connection connections/acp_opencode.json --plan testplans/acp_default.json --label qwen4-opencode --judge claude
  python -m localaitest list --plan testplans/acp_default.json
  python -m localaitest judge results/qwen4_mcp_2026-12-16_10-00-00
"""


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--connection", "-c", required=True, help="connection JSON file")
    p.add_argument("--plan", "-p", required=True, help="test plan JSON file")
    p.add_argument("--label", "-l", required=True, help="label used in the session folder name")
    p.add_argument("--only", help="comma-separated test ids or tags to run")
    p.add_argument("--repeat", type=int, help="run every test N times (overrides the plan)")
    p.add_argument("--timeout-min", type=float, help="timeout per test in minutes (overrides the plan)")
    p.add_argument("--judge", choices=["auto", "claude", "none"], default="auto",
                   help="quality validation: claude = Claude Code judge, none = leave for manual review, "
                        "auto = claude when the claude command exists (default)")
    p.add_argument("--judge-cmd", default="claude", help="command for the judge (default: claude)")
    p.add_argument("--judge-model", help="model for the judge, e.g. opus or sonnet")
    p.add_argument("--out", "-o", default="results", help="results root folder (default: results)")
    p.add_argument("--save-raw", action="store_true", help="also save raw HTTP response streams")
    p.add_argument("--dry-run", action="store_true", help="validate files and show what would run")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="localaitest", description="Benchmark local LLM setups.",
                                 epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="command", required=True)

    m = sub.add_parser("mcp", help="test the bare model over its HTTP API", epilog=EPILOG,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    _common(m)
    m.add_argument("--temperature", type=float, help="sampling temperature")
    m.add_argument("--max-tokens", type=int, help="max output tokens per response")
    m.add_argument("--reasoning-effort", help="reasoning_effort sent to the API (e.g. none, low, high)")
    m.add_argument("--no-stream", action="store_true", help="disable streaming (TTFT and read speed become unavailable)")
    m.add_argument("--param", action="append", default=[], metavar="KEY=JSON",
                   help="extra request parameter, e.g. --param top_p=0.9 (repeatable)")

    a = sub.add_parser("acp", help="test the model driven by an agent (opencode acp, Claude Code, …)", epilog=EPILOG,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    _common(a)
    a.add_argument("--max-turns", type=int, help="max agent turns (drivers that support it)")
    a.add_argument("--agent-model", help="model passed to the agent (drivers that support it)")
    a.add_argument("--no-proxy", action="store_true", help="do not meter through the proxy; use the agent's own numbers")

    ls = sub.add_parser("list", help="list the tests of a plan")
    ls.add_argument("--plan", "-p", required=True)

    j = sub.add_parser("judge", help="(re)judge a finished session with Claude Code")
    j.add_argument("session", help="session folder")
    j.add_argument("--only", help="comma-separated test ids or run folder names")
    j.add_argument("--force", action="store_true", help="also re-judge runs that already have a score")
    j.add_argument("--judge-cmd", default="claude")
    j.add_argument("--judge-model")
    return ap


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    try:
        return _dispatch(args)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


def _dispatch(args: argparse.Namespace) -> int:
    from .runner import Session, build_tests, rejudge

    if args.command == "list":
        plan = load_plan(args.plan)
        tests = build_tests(plan, {}, None)
        print(f"{plan.name} ({plan.mode}) — {plan.description}")
        for t in tests:
            print(f"  {t.id:<24} {t.title}  [timeout {t.timeout_min:g} min, repeat {t.repeat}, "
                  f"checks {len(t.checks)}{', tags ' + ','.join(t.tags) if t.tags else ''}]")
        return 0

    if args.command == "judge":
        only = [s.strip() for s in args.only.split(",")] if args.only else None
        return rejudge(Path(args.session), args.judge_cmd, args.judge_model, only, args.force)

    mode = args.command
    conn = load_connection(args.connection)
    plan = load_plan(args.plan)
    if conn.mode != mode:
        raise ConfigError(f"{conn.path.name} is a '{conn.mode}' connection; use it with the '{conn.mode}' command")
    if plan.mode != mode:
        raise ConfigError(f"{plan.path.name} is a '{plan.mode}' plan; use it with the '{plan.mode}' command")

    overrides: dict = {}
    if args.repeat:
        overrides["repeat"] = args.repeat
    if args.timeout_min:
        overrides["timeout_min"] = args.timeout_min
    params: dict = {}
    if mode == "mcp":
        if args.temperature is not None:
            params["temperature"] = args.temperature
        if args.max_tokens:
            params["max_tokens"] = args.max_tokens
        if args.reasoning_effort:
            params["reasoning_effort"] = args.reasoning_effort
        if args.no_stream:
            params["stream"] = False
        for kv in args.param:
            if "=" not in kv:
                raise ConfigError(f"--param needs KEY=VALUE: {kv}")
            k, v = kv.split("=", 1)
            try:
                params[k] = json.loads(v)
            except json.JSONDecodeError:
                params[k] = v
    else:
        if args.max_turns:
            overrides["max_turns"] = args.max_turns
        if args.agent_model:
            conn.agent["model"] = args.agent_model
        if args.no_proxy:
            conn.proxy = False

    only = [s.strip() for s in args.only.split(",")] if args.only else None
    tests = build_tests(plan, overrides, only)
    if not tests:
        raise ConfigError("No tests selected")

    judge_mode = args.judge
    if judge_mode == "auto":
        judge_mode = "claude" if claude_available(args.judge_cmd) else "none"
    elif judge_mode == "claude" and not claude_available(args.judge_cmd):
        raise ConfigError(f"--judge claude: '{args.judge_cmd}' not found on PATH")

    cli_args = {k: v for k, v in vars(args).items()}
    session = Session(conn, plan, tests, args.label, Path(args.out).resolve(), judge_mode, args.judge_cmd,
                      args.judge_model, cli_args, params, save_raw=args.save_raw)
    if args.dry_run:
        print(f"Connection: {conn.name} ({conn.path})  mode {conn.mode}"
              + (f"  driver {conn.agent.get('driver')}" if mode == "acp" else f"  {conn.api['format']} {conn.api['base_url']}"))
        print(f"Plan: {plan.name}  ({len(tests)} tests)   judge: {judge_mode}   params: {params or '-'}")
        print(f"Session folder would be: {session.dir.parent / (session.dir.name.rsplit('_', 2)[0] + '_' + datetime.now().strftime('%Y-%m-%d_%H-%M-%S'))}")
        n = 0
        for t in tests:
            for r in range(1, t.repeat + 1):
                n += 1
                print(f"  {n:02d}_{t.id}{'_r' + str(r) if t.repeat > 1 else ''}: {t.title} "
                      f"(timeout {t.timeout_min:g} min, {len(t.checks)} checks)")
        return 0
    return session.run()
