# Offline read-only register research

This command-line scanner is a manual engineering utility and is outside the
one-compressor pilot runtime. The pilot dashboard does not expose on-demand
extended-register or VSD scan controls or APIs.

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

The command-line scanner retains one request per catalog definition so each
exploratory result has its own response timing. Stop the pilot dashboard before
running it to avoid two processes polling the controller at the same time.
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
