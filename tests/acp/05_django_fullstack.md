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
- A management command `seed_demo` that creates a demo user and a board with sample tasks.
- Tests (`python manage.py test`): at least 10 tests covering models, views, API permissions (a user cannot move another user's tasks) and the move/reorder logic.

Run migrations and the tests yourself with the `.venv` interpreter and fix failures before you finish. Add a `README.md` with setup and run instructions.

## Rubric
Correct and secure Django (auth, per-user scoping, CSRF, permission checks on the API, no N+1 in the board view), sound data model with ordering, working drag-and-drop with real animations, clean templates/static organisation, meaningful passing tests, working seed command and README. Failing checks weigh heavily.

## Checks
```json
[
  {"type": "file_exists", "label": "manage.py", "glob": "manage.py"},
  {"type": "file_exists", "label": "requirements.txt", "glob": "requirements.txt"},
  {"type": "file_exists", "label": "venv", "glob": ".venv/pyvenv.cfg"},
  {"type": "shell", "label": "manage.py check", "cmd": "{venv_python} manage.py check", "timeout_s": 300},
  {"type": "shell", "label": "migrate", "cmd": "{venv_python} manage.py migrate --noinput", "timeout_s": 300},
  {"type": "shell", "label": "seed_demo", "cmd": "{venv_python} manage.py seed_demo", "timeout_s": 300},
  {"type": "shell", "label": "manage.py test", "cmd": "{venv_python} manage.py test --noinput", "timeout_s": 900, "pattern": "OK"},
  {"type": "regex", "label": ">= 10 test methods", "target": "file:**/test*.py", "pattern": "def test_", "min_count": 10},
  {"type": "regex", "label": "reduced-motion support", "target": "file:**/*.js+file:**/*.css", "pattern": "prefers-reduced-motion"}
]
```
