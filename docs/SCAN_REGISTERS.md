# Read-only register scan

`scan_registers.py` records a short register snapshot for comparison with the
compressor HMI. It writes to the existing SQLite tables with
`poll_group = 'scan'` and `source = 'scan'`. By default it uses the separate
database `data/register_scan.sqlite3` so exploratory values do not mix with
the dashboard's curated production history.

Stop the dashboard collector before scanning so two processes do not poll the
controller at the same time.

## Recommended first scan

This scans all catalog entries with a validated input-register function code
(currently 235 definitions) for five minutes:

```powershell
.venv\Scripts\python.exe scan_registers.py --duration 300 --pause 0.05
```

Use `--database data/sullairlink.sqlite3` only when intentionally recording
scan data into the dashboard database.

The dashboard's on-demand extended and VSD scans use bounded contiguous
input-register reads where possible and fall back to individual reads when a
controller rejects a block. The command-line scanner retains one request per
catalog definition so each exploratory result has its own response timing.
Dashboard scan jobs run asynchronously and release the shared Modbus lock
between requests so live collection can continue during long scans.
The output shows one line per completed pass. The scan includes raw words, decoded
values, timestamps, response time, and read errors. Catalog entries
whose function code is not validated—such as the user log sections—are not
guessed or queried.

## Optional holding-register scan

Holding-register reads are still read-only, but the controller may reject
some documented ranges. Include them explicitly:

```powershell
.venv\Scripts\python.exe scan_registers.py --duration 300 --include-holding
```

This adds the 55 validated holding-register definitions. No write function is
used by the scanner.
