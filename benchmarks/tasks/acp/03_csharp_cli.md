---
id: csharp-cli
title: Complex algorithmic C# CLI tool
timeout_min: 90
tags: [code, csharp]
---
## Prompt
Build a .NET 8 (or newer) command-line tool called **DepGraph** in C# that analyses project dependency graphs.

Input: a text file where each line is `Package -> Dep1, Dep2, ...` (a package with no dependencies is written `Package ->`). Lines starting with `#` are comments. Edges may have an optional weight (`A -> B:3, C`) meaning build cost; the default weight is 1.

Commands:
- `depgraph order <file>` — print a valid build order (topological sort; ties broken alphabetically so output is deterministic). If there is a cycle, exit with code 2 and print every cycle found (each as `A -> B -> C -> A`), using Tarjan's strongly connected components.
- `depgraph path <file> <from> <to>` — the cheapest dependency path by total weight (Dijkstra), printed with its cost, or exit code 3 when there is no path.
- `depgraph impact <file> <package>` — all packages that directly or transitively depend on `<package>`, sorted, with their distance in edges.
- `depgraph stats <file>` — node count, edge count, longest dependency chain (critical path by weight, DAG only) and the 3 packages with the most dependents.
- `--json` flag on every command to output JSON instead of text; `--help` for usage.
- Clear error messages and non-zero exit codes for unreadable files, unknown packages and malformed lines (report the line number).

Structure (all in the current directory):
- `DepGraph.sln` at the root
- `src/DepGraph/` — the console app (keep parsing, algorithms and output formatting in separate classes; no third-party graph libraries)
- `tests/DepGraph.Tests/` — xUnit tests covering every algorithm and edge cases (cycles, self-loops, disconnected graphs, ties, weights, malformed input): at least 15 tests
- `samples/` — at least two sample input files, one with a cycle
- `README.md` — usage examples with real output

Run scripts (required, the grader runs them), in the current directory:
- `test.bat` — builds the solution and runs all tests (`dotnet test`), exiting with the test result's exit code.
- `run.bat` — builds the app once, then runs every command on the sample files: `order` on a valid sample and on the cyclic one, `path`, `impact`, `stats`, one command with `--json`, and `--help`. Print a heading line before each command. The expected non-zero exits (the cycle, a missing path) must not stop the script; `run.bat` exits 0 when every command behaved as documented.

Both scripts must start with `cd /d "%~dp0"` so they work from any folder, must not use `pause` or wait for input, and must exit with a non-zero code when a step fails. Run both yourself before you finish.

Build and run the tests yourself, and fix any failures before you finish.

## Rubric
Correct algorithms (deterministic Kahn/DFS topo sort, Tarjan SCC reporting all cycles, Dijkstra with weights, reverse-reachability with distances, weighted critical path); clean separation of concerns and idiomatic modern C#; all commands and --json implemented; meaningful exit codes and error messages; tests are real and pass; README accurate. Build/test check failures weigh heavily. `test.bat` and `run.bat` exist, work from any folder and pass.

## Checks
```json
[
  {"type": "file_exists", "label": "solution file", "glob": "*.sln*"},
  {"type": "file_exists", "label": "test project", "glob": "tests/**/*.csproj"},
  {"type": "file_exists", "label": "sample inputs", "glob": "samples/*", "min_count": 2},
  {"type": "shell", "label": "dotnet build", "cmd": "dotnet build --nologo -v q", "timeout_s": 900},
  {"type": "shell", "label": "dotnet test", "cmd": "dotnet test --nologo -v q", "timeout_s": 900, "pattern": "Passed!|passed"},
  {"type": "regex", "label": ">= 15 test methods", "target": "file:tests/**/*.cs", "pattern": "\\[(Fact|Theory)\\]", "min_count": 15},
  {"type": "file_exists", "label": "test.bat exists", "glob": "test.bat"},
  {"type": "file_exists", "label": "run.bat exists", "glob": "run.bat"},
  {"type": "not_regex", "label": "no pause in scripts", "target": "file:test.bat+file:run.bat", "pattern": "^\\s*pause\\b", "flags": "im"},
  {"type": "shell", "label": "test.bat", "cmd": ".\\test.bat", "timeout_s": 900},
  {"type": "shell", "label": "run.bat", "cmd": ".\\run.bat", "timeout_s": 900, "pattern": "->"}
]
```
