# SullairLink System Architecture

SullairLink is organized as a read-only monitoring system with clear boundaries
between transport, register interpretation, collection, storage, and the web
dashboard.

```text
Modbus TCP
    |
    v
src/sullairlink/modbus/ and read services
    |
    v
src/sullairlink/registers/  ->  decoded measurements
    |
    v
src/sullairlink/collection/
    |\
    | \__ live dashboard snapshot
    v
src/sullairlink/storage/  ->  SQLite history
    |
    v
src/sullairlink/web/      ->  browser dashboard and register previews
```

## Package responsibilities

- `core/` contains shared configuration and application exceptions.
- `registers/` contains the STS and WS Controller catalogs, address rules,
  scaling, and decoders. It never performs Modbus I/O.
- `modbus/` is reserved for reusable read-only transport helpers.
- `collection/` schedules polls and publishes the current machine snapshot.
- `storage/` records catalog versions, polls, and register observations in
  SQLite.
- `web/` serves the local dashboard and calls application services; it should
  not own register definitions.
- `tools/` contains manual scans and diagnostics outside the one-compressor
  pilot runtime. Stop the running collector before using tools that query the
  compressor.
- `specifications/` stores the source PDFs used to build and validate the
  catalog.

## Runtime commands

From the repository root:

```powershell
$env:PYTHONPATH = "src;."
python -m sullairlink
python -m unittest discover -s tests -p "test_*.py"
python tools/scan_registers.py --help
```

The dashboard and collector are read-only. Database logging can be disabled
from the dashboard while live Modbus reads continue.
