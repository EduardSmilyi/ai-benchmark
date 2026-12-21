---
id: django-fullstack
title: Full-stack Django + animated JS + SQLite
timeout_min: 120
tags: [code, fullstack, python]
---
## Prompt
Build a full-stack web application **"FlowBoard"** — a Kanban task board — with **Python Django** (latest stable), **SQLite**, and a lively JavaScript frontend, in the current directory.

Setup (required, the grader relies on it):
- Create a virtual environment in `.venv` in the current directory and install dependencies into it; list them in `requirements.txt`.
- `manage.py` must be in the current directory; use SQLite (`db.sqlite3`).

Features:
- User registration, login and logout (Django auth); each user sees only their own boards.
- Models: Board, Column (ordered), Task (title, description, priority, due date, labels, position, completed_at), Label; proper relations, constraints and `__str__`; registered in the Django admin.
- Server-rendered pages (Django templates) for board list, board view, task create/edit, plus a small JSON API (`/api/...`) used by the frontend to move tasks between columns and reorder them (CSRF-protected, permission-checked).
- Frontend in vanilla JS (no build step needed): drag-and-drop of tasks between columns with smooth animated reordering (FLIP technique or Web Animations API), animated modals, toast notifications, a celebratory animation when a task moves to "Done", and an animated progress bar per board. Respect `prefers-reduced-motion`.
- A management command `seed_demo` (safe to run again: it must not duplicate data) that creates a demo user with username `demo` and password `demo12345`, owning three example boards, each with its own columns, labels and realistic tasks (varied priorities, due dates, some completed):
  - **Apartment cleaning** — a household to-do list (e.g. To do / Doing / Done; rooms as labels).
  - **Portfolio website — Scrum** — a Scrum project for developing a portfolio web site (e.g. Backlog / Sprint / In progress / Review / Done; user stories, estimates in the description).
  - **QA test plan — RTS game** — a QA test plan for a real-time strategy game in the style of StarCraft with original names (e.g. To test / Testing / Failed / Passed; test cases for units, resources, pathfinding, multiplayer, balance).
- Tests (`python manage.py test`): at least 10 tests covering models, views, API permissions (a user cannot move another user's tasks) and the move/reorder logic.

Run scripts (required, the grader runs `test.bat`), in the current directory, both using the `.venv` interpreter (`.venv\Scripts\python`):
- `test.bat` — runs `manage.py check`, `manage.py migrate --noinput` and `manage.py test --noinput`, stopping at the first failure and exiting with its code.
- `run.bat` — applies migrations, runs `seed_demo` (it must be safe to run again), then starts `manage.py runserver` (it keeps running until Ctrl+C).

Both scripts must start with `cd /d "%~dp0"` so they work from any folder, must not use `pause` or wait for input (only the server started by `run.bat` keeps running), and must exit with a non-zero code when a step fails. Run both yourself before you finish.

Run migrations and the tests yourself with the `.venv` interpreter and fix failures before you finish. Add a `README.md` with setup and run instructions.

## Rubric
Correct and secure Django (auth, per-user scoping, CSRF, permission checks on the API, no N+1 in the board view), sound data model with ordering, working drag-and-drop with real animations, clean templates/static organisation, meaningful passing tests, working seed command (user `demo` / `demo12345` can log in and sees three distinct, believable example boards: apartment cleaning, portfolio-site Scrum project, RTS game QA test plan) and README. Failing checks weigh heavily. `test.bat` and `run.bat` exist, use the `.venv` interpreter and work from any folder; `test.bat` passes.

## Checks
```json
[
  {"type": "file_exists", "label": "manage.py", "glob": "manage.py"},
  {"type": "file_exists", "label": "requirements.txt", "glob": "requirements.txt"},
  {"type": "file_exists", "label": "venv", "glob": ".venv/pyvenv.cfg"},
  {"type": "shell", "label": "manage.py check", "cmd": "{venv_python} manage.py check", "timeout_s": 300},
  {"type": "shell", "label": "migrate", "cmd": "{venv_python} manage.py migrate --noinput", "timeout_s": 300},
  {"type": "shell", "label": "seed_demo", "cmd": "{venv_python} manage.py seed_demo", "timeout_s": 300},
  {"type": "shell", "label": "seed_demo again (idempotent)", "cmd": "{venv_python} manage.py seed_demo", "timeout_s": 300},
  {"type": "shell", "label": "demo login + 3 boards", "cmd": "{venv_python} manage.py shell -c \"from django.apps import apps; from django.contrib.auth import authenticate; u = authenticate(username='demo', password='demo12345'); assert u, 'demo login failed'; B = [m for m in apps.get_models() if m.__name__ == 'Board'][0]; f = [x.name for x in B._meta.fields if x.is_relation and x.related_model == type(u)][0]; n = B.objects.filter(**dict([(f, u)])).count(); print('demo boards:', n); assert n == 3, 'expected 3 boards'\"", "timeout_s": 300, "pattern": "demo boards: 3"},
  {"type": "shell", "label": "manage.py test", "cmd": "{venv_python} manage.py test --noinput", "timeout_s": 900, "pattern": "OK"},
  {"type": "regex", "label": ">= 10 test methods", "target": "file:**/test*.py", "pattern": "def test_", "min_count": 10},
  {"type": "regex", "label": "reduced-motion support", "target": "file:**/*.js+file:**/*.css", "pattern": "prefers-reduced-motion"},
  {"type": "file_exists", "label": "test.bat exists", "glob": "test.bat"},
  {"type": "file_exists", "label": "run.bat exists", "glob": "run.bat"},
  {"type": "not_regex", "label": "no pause in test.bat", "target": "file:test.bat", "pattern": "^\\s*pause\\b", "flags": "im"},
  {"type": "shell", "label": "test.bat", "cmd": ".\\test.bat", "timeout_s": 900},
  {"type": "regex", "label": "run.bat starts the server with .venv", "target": "file:run.bat", "pattern": "\\.venv.*runserver"}
]
```
