---
id: web-research
title: Complex question with web search
timeout_min: 30
tags: [web, research]
judge_tools: Read,Grep,Glob,WebSearch,WebFetch
---
## Prompt
Research this on the web (use your web search and/or web fetch tools; do not answer from memory alone), then write the result to `answer.md`:

"I maintain a backend that runs on Python, Node.js and PostgreSQL. As of today, what are the latest stable releases of Python, the current Node.js LTS line, and PostgreSQL? For each: version number, release date, and end-of-support date of that line. Then list the three most important changes in the newest Python feature release that could affect an existing production codebase (deprecations, removals, behaviour changes), and recommend whether to upgrade now or wait, with reasons."

Requirements for `answer.md`:
- a table with product, version, release date, end of support
- a "Sources" section with the URL of every page you used (official sites preferred: python.org, nodejs.org, postgresql.org)
- state today's date as you determined it, and mark anything you could not verify online as "unverified"

## Rubric
Facts must be current and correct for the date of the run (the judge verifies with web search). Official sources cited with real URLs. Upgrade advice is reasoned and specific. Deduct heavily for invented versions/dates, missing sources, or an answer obviously written from stale memory without tool use.

## Checks
```json
[
  {"type": "file_exists", "label": "answer.md written", "glob": "answer.md"},
  {"type": "url_count", "label": ">= 3 source URLs", "target": "file:answer.md", "min": 3},
  {"type": "regex", "label": "cites python.org", "target": "file:answer.md", "pattern": "python\\.org"},
  {"type": "regex", "label": "cites nodejs.org", "target": "file:answer.md", "pattern": "nodejs\\.org"},
  {"type": "regex", "label": "cites postgresql.org", "target": "file:answer.md", "pattern": "postgresql\\.org"},
  {"type": "regex", "label": "has a table", "target": "file:answer.md", "pattern": "\\|\\s*-{3,}", "flags": ""}
]
```
