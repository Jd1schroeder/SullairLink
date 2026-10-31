# SullairLink repository instructions

The reusable HMI design guidance for this project is maintained in
`.codex/skills/hmi-design-light/SKILL.md`.

Use that skill for all dashboard, SCADA, operator-display, trend, alarm,
register-detail, and industrial HMI work. Keep the interface read-only unless
the task explicitly authorizes controller write commands.

Project conventions:

- Keep Python package code under `src/sullairlink/`.
- Keep Vue frontend source under `frontend/src/` and build output under
  `src/sullairlink/web/dist/`.
- Run `npm.cmd run typecheck` and `npm.cmd run build` from `frontend/` after
  frontend changes.
- Run Python tests with `PYTHONPATH=src;.` from the repository root.
- Do not commit secrets, local databases, virtual environments, or temporary
  files.
