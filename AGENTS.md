# SullairLink repository instructions

The reusable HMI design guidance for this project is maintained in
`.codex/skills/hmi-design-full/SKILL.md`.

Use that skill for all dashboard, SCADA, operator-display, trend, alarm,
register-detail, and industrial HMI work. Keep the interface read-only unless
the task explicitly authorizes controller write commands.

Use `.codex/skills/time-series-reliability/SKILL.md` for time-series
collection, SQLite history, retention, trend-data semantics, rollups, and
telemetry delivery. Load its mathematical or historian-compression reference
when those details apply.

Project conventions:

- Keep Python package code under `src/sullairlink/`.
- Keep Vue frontend source under `frontend/src/` and build output under
  `src/sullairlink/web/dist/`.
- Run `npm.cmd run typecheck` and `npm.cmd run build` from `frontend/` after
  frontend changes.
- Run Python tests with `PYTHONPATH=src;.` from the repository root.
- Keep VS Code Python analysis at the workspace setting `basic` in
  `.vscode/settings.json`; do not override it with a stricter personal mode
  for this repository unless the resulting diagnostics are addressed.
- Give empty collections an explicit element type (for example,
  `chars: list[int] = []`) so Pylance does not propagate `Unknown` through
  later operations. Fix typing at the source instead of suppressing analyzer
  diagnostics inline.
- Do not commit secrets, local databases, virtual environments, or temporary
  files.
