# SullairLink

Read-only Modbus TCP monitoring and register discovery for Sullair compressors.

## Start the dashboard

```powershell
$env:PYTHONPATH = "src;."
python -m sullairlink
```

Then open <http://127.0.0.1:8765>.

On Windows, double-click `start_dashboard.bat` in the repository root. It
starts the dashboard with the project virtual environment and opens the local
dashboard in your default browser. Close the SullairLink console window to
stop the server.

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
See [docs/COMPRESSOR_DATA_MAP.md](docs/COMPRESSOR_DATA_MAP.md) for the first-pass
Modbus address map and current collection set. The map is being reconciled
before it becomes the application's source of truth.
See [docs/TELEMETRY_TRACKING_RULES.md](docs/TELEMETRY_TRACKING_RULES.md) for
the proposed AI telemetry selection and sampling policy.
See [docs/NETWORK_TOPOLOGY.md](docs/NETWORK_TOPOLOGY.md) for the Pi,
controller, and dashboard network map.
See [docs/DATA_DELIVERY.md](docs/DATA_DELIVERY.md) for optional remote API
export configuration and the payload contract.
