# SullairLink

Read-only Modbus TCP monitoring and register discovery for Sullair compressors.

## Start the dashboard

```powershell
$env:PYTHONPATH = "src;."
python -m sullairlink
```

Then open <http://127.0.0.1:8765>.

The dashboard frontend is built with Vue 3, TypeScript, and Vite. The generated
frontend is included under `src/sullairlink/web/dist/`, so the Python server can
run without Node after checkout. Rebuild it after frontend changes with:

```powershell
cd frontend
npm.cmd install
npm.cmd run typecheck
npm.cmd run build
cd ..
```

## Project layout

- `src/sullairlink/` — application package
- `tests/` — automated tests
- `tools/` — register scans and diagnostics
- `docs/` — architecture and register documentation
- `specifications/` — source Modbus specifications
- `data/` — local SQLite databases, excluded from Git

See [docs/SYSTEM_ARCHITECTURE.md](docs/SYSTEM_ARCHITECTURE.md) for the system
boundaries and operating commands.
