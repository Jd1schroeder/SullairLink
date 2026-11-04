# SullairLink local storage

The first SQLite storage version is implemented in
[`storage/database.py`](D:/Apps/SullairLink/storage/database.py).

The initialized database is:

```text
data/sullairlink.sqlite3
```

It contains:

- a versioned copy of the register catalog;
- compressor identity and connection settings;
- poll-run records with connection state and error counts;
- raw register words and decoded values;
- alarm-event and metric-rollup tables reserved for the next collector stage.

The storage layer does not contact the compressor and does not expose Modbus
write operations.

When `sullair_dashboard.py` is run, its read-only background collector
initializes this database, synchronizes the catalog, and records the live
dashboard registers every 5 seconds. Durable history is sampled independently
at five minutes by default, so continuous operation does not create one
SQLite row for every live display poll. The seven controller counters are
sampled by the same history cadence. Raw numeric observations are retained for
30 days by default, then compacted into hourly min/average/max/first/last
rollups. Rollups remain available through the trend API until the configured
retention window expires; the collector purges expired history once per hour.
If the compressor is offline, the next due poll is still recorded with
`connection_state = 'offline'` so connection history remains visible.

The live dashboard includes a `Database logging` toggle. Turning it off keeps
Modbus polling and live display updates active but skips poll-run and register-
observation inserts. The setting is runtime-only and defaults to ON after a
restart; existing history is never deleted.

## Collector usage

```python
from storage.database import RegisterObservation, SullairDatabase

db = SullairDatabase()
db.initialize()
catalog_version = db.sync_catalog()
compressor_id = db.ensure_compressor()

db.record_poll(
    compressor_id=compressor_id,
    catalog_version=catalog_version,
    poll_group="fast",
    source="scheduled",
    connection_state="connected",
    observations=[
        RegisterObservation(
            register_key="package_discharge_pressure",
            raw_words=(1607,),
            decoded_numeric=100.4375,
            unit="PSIG",
        )
    ],
)
```

Values are stored as raw words plus typed decoded fields. Counters should be
stored as numeric minutes or counts; the dashboard can format them as
hours:minutes later.
