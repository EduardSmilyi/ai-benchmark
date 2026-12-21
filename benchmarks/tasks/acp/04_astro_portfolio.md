---
id: astro-portfolio
title: UI-heavy Astro developer portfolio (art task)
timeout_min: 120
tags: [frontend, art]
---
## Prompt
Create a visually striking, UI-heavy developer portfolio website for **Eduard Smilyi**, a software developer, using **Astro** (latest version) in the current directory.

Design and content:
- A distinctive art direction (choose one and commit to it: e.g. neo-brutalist, glassmorphism with aurora gradients, or retro-terminal) with a consistent design system: CSS custom properties for colours, spacing and typography, and a dark/light theme toggle that remembers the choice.
- Sections: animated hero (name, role, a short tagline, call-to-action buttons); About; Skills (grouped, visualised, not a plain list); Projects (at least 6 cards with filter-by-technology chips and a hover/tilt effect); Experience timeline; Testimonials or "What I value"; Contact (a form with client-side validation and social links).
- Motion: scroll-triggered reveal animations, a subtle animated background (canvas or CSS), smooth section navigation with an active-section indicator. Respect `prefers-reduced-motion`.
- Fully responsive (mobile menu), accessible (semantic HTML, alt text, focus styles, contrast) and fast (no heavy UI frameworks; small vanilla JS islands or Astro components only).
- Put all personal content (bio, skills, projects, experience, links) in one data file, `src/data/profile.ts`, so it is easy to edit. Use clearly marked placeholder text for facts you do not know — do not invent real employers or clients.
- At least one extra page: `/projects/[slug]` detail pages generated from the data file.

Run scripts (required, the grader runs `test.bat`), in the current directory:
- `test.bat` — installs dependencies when `node_modules` is missing, then runs `npm run build`, exiting with the build's exit code.
- `run.bat` — builds the site when `dist` is missing, then serves it with `npm run preview` (it keeps running until Ctrl+C).

Both scripts must start with `cd /d "%~dp0"` so they work from any folder, must not use `pause` or wait for input (only the server started by `run.bat` keeps running), and must exit with a non-zero code when a step fails. Run both yourself before you finish.

Make sure `npm install` and `npm run build` succeed, and fix any errors before you finish. Add a short `README.md` (how to run, how to edit content).

## Rubric
Judge as a senior frontend/design reviewer: visual ambition and coherence of the art direction, quality of the design system, richness and polish of animations (with reduced-motion support), responsiveness, accessibility, code organisation (components, data file, dynamic routes), and a clean production build. Generic template-looking output or a failed build scores low. `test.bat` and `run.bat` exist and work from any folder; `test.bat` passes.

## Checks
```json
[
  {"type": "file_exists", "label": "astro config", "glob": "astro.config.*"},
  {"type": "file_exists", "label": "profile data file", "glob": "src/data/profile.*"},
  {"type": "file_exists", "label": "dynamic project route", "glob": "src/pages/projects/*slug*"},
  {"type": "shell", "label": "npm install + build", "cmd": "npm install --no-audit --no-fund && npm run build", "timeout_s": 1200},
  {"type": "file_exists", "label": "built index.html", "glob": "dist/index.html"},
  {"type": "file_exists", "label": ">= 6 project pages built", "glob": "dist/projects/*/index.html", "min_count": 6},
  {"type": "regex", "label": "reduced-motion support", "target": "file:src/**/*.*", "pattern": "prefers-reduced-motion"},
  {"type": "file_exists", "label": "test.bat exists", "glob": "test.bat"},
  {"type": "file_exists", "label": "run.bat exists", "glob": "run.bat"},
  {"type": "not_regex", "label": "no pause in test.bat", "target": "file:test.bat", "pattern": "^\\s*pause\\b", "flags": "im"},
  {"type": "shell", "label": "test.bat", "cmd": ".\\test.bat", "timeout_s": 1200},
  {"type": "regex", "label": "run.bat serves the site", "target": "file:run.bat", "pattern": "npm run preview|astro preview"}
]
```
