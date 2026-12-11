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

## Update the Raspberry Pi

On a Pi installation running as the `sullairlink.service` systemd service,
open the dashboard locally on the Pi and select **Software update**. Review the
installed commit, then choose **Check for updates** to see the latest GitHub
commit. Choose **Install this update** to install it and restart the service.
The compiled dashboard assets are tracked in this repository, so the Pi does
not need to rebuild the Vue frontend for each update. The updater is limited to
loopback requests, requires a clean `main` checkout, and refuses to overwrite
local changes or local-only commits. A software update briefly pauses polling;
it never sends Modbus write commands.

Frontend changes must include a freshly built and committed
`src/sullairlink/web/dist/` directory before an update is available on the Pi.
The first installation of the Software update feature must still be deployed
manually; the dashboard button handles later updates.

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
- `frontend/src/` — Vue dashboard source; `components/` contains UI components,
  and `composables/` contains state and lifecycle logic with a distinct
  responsibility
- `tests/` — automated tests
- `tools/` — register scans and diagnostics
- `docs/` — architecture and register documentation
- `specifications/` — source Modbus specifications
- `data/` — local SQLite databases, excluded from Git

See [docs/SYSTEM_ARCHITECTURE.md](docs/SYSTEM_ARCHITECTURE.md) for the system
boundaries and operating commands.
The one-compressor pilot defaults to sampling STS process and status points
every 30 seconds and accumulated-use counters every 5 minutes. Set a baseline
poll interval in Data collection settings, then configure register-specific
polling and save policies in Registry Explorer. Pilot presentation metadata is
declared as `PILOT_TELEMETRY` in
[`src/sullairlink/collection/collector.py`](src/sullairlink/collection/collector.py);
the overview uses its display metadata, while persisted Registry Explorer
policies determine scheduled points and per-register cadence.

See [docs/COMPRESSOR_DATA_MAP.md](docs/COMPRESSOR_DATA_MAP.md) for the readable
Modbus address inventory and evidence notes. Its scheduled-collection table
documents the runtime selection. See
[docs/TELEMETRY_TRACKING_RULES.md](docs/TELEMETRY_TRACKING_RULES.md) for the
implemented pilot's purpose, cadence rationale, and exclusions.
See [docs/NETWORK_TOPOLOGY.md](docs/NETWORK_TOPOLOGY.md) for the Pi,
controller, and dashboard network map.
See [docs/DATA_DELIVERY.md](docs/DATA_DELIVERY.md) for optional remote API
export configuration and the payload contract.

The running pilot dashboard polls and displays only the selected telemetry set.
Legacy on-demand extended-register and VSD scans have been removed from the
runtime UI and API. Manual register research scripts under `tools/` remain
available for offline engineering work and should not be run alongside the
pilot collector.
