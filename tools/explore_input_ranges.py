"""Read-only raw scan of bounded undocumented Modbus input-register ranges."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import sqlite3
import time
from typing import Any

from pymodbus.client import ModbusTcpClient

from sullairlink.storage.database import utc_now


DEFAULT_RANGES = ((50001, 50165), (53001, 53258))

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS exploration_runs (
    id INTEGER PRIMARY KEY,
    started_at_utc TEXT NOT NULL,
    finished_at_utc TEXT NOT NULL,
    host TEXT NOT NULL,
    port INTEGER NOT NULL,
    device_id INTEGER NOT NULL,
    function_code INTEGER NOT NULL,
    range_text TEXT NOT NULL,
    request_count INTEGER NOT NULL,
    success_count INTEGER NOT NULL,
    error_count INTEGER NOT NULL,
    connection_state TEXT NOT NULL,
    error_text TEXT
);

CREATE TABLE IF NOT EXISTS exploration_values (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL,
    captured_at_utc TEXT NOT NULL,
    documented_address INTEGER NOT NULL,
    wire_address INTEGER NOT NULL,
    function_code INTEGER NOT NULL,
    raw_word INTEGER,
    status TEXT NOT NULL,
    response_ms INTEGER,
    error_text TEXT,
    FOREIGN KEY (run_id) REFERENCES exploration_runs(id)
);

CREATE INDEX IF NOT EXISTS idx_exploration_values_address_time
    ON exploration_values(documented_address, captured_at_utc);
CREATE INDEX IF NOT EXISTS idx_exploration_values_run
    ON exploration_values(run_id);
"""


@dataclass(frozen=True, slots=True)
class ExploreConfig:
    host: str = "169.254.1.3"
    port: int = 502
    device_id: int = 1
    timeout_seconds: float = 2.0
    pause_seconds: float = 0.05
    interval_seconds: float = 0.0
    duration_seconds: float = 300.0
    ranges: tuple[tuple[int, int], ...] = DEFAULT_RANGES


def parse_ranges(value: str) -> tuple[tuple[int, int], ...]:
    ranges = []
    for item in value.split(','):
        start_text, end_text = item.strip().split('-', 1)
        start, end = int(start_text), int(end_text)
        if start < 1 or end < start or end > 65536:
            raise ValueError(f"Invalid register range: {item}")
        ranges.append((start, end))
    if not ranges:
        raise ValueError('At least one register range is required')
    return tuple(ranges)


class InputRangeExplorer:
    def __init__(self, database_path: str | Path, *, config: ExploreConfig | None = None, client_factory=ModbusTcpClient):
        self.path = Path(database_path)
        self.config = config or ExploreConfig()
        self.client_factory = client_factory
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as connection:
            connection.execute('PRAGMA journal_mode = WAL')
            connection.execute('PRAGMA synchronous = NORMAL')
            connection.executescript(SCHEMA_SQL)

    def scan_once(self) -> dict[str, Any]:
        started = utc_now()
        requests = [(address, address - 1) for start, end in self.config.ranges for address in range(start, end + 1)]
        values = []
        connected = False
        connection_error = None
        client = self.client_factory(
            host=self.config.host,
            port=self.config.port,
            timeout=self.config.timeout_seconds,
            retries=0,
        )
        try:
            if not client.connect():
                connection_error = 'TCP connection failed'
            else:
                connected = True
                for documented_address, wire_address in requests:
                    request_started = time.perf_counter()
                    captured = utc_now()
                    try:
                        response = client.read_input_registers(
                            address=wire_address,
                            count=1,
                            device_id=self.config.device_id,
                        )
                        response_ms = int((time.perf_counter() - request_started) * 1000)
                        if response.isError():
                            values.append((captured, documented_address, wire_address, None, 'error', response_ms, str(response)))
                        else:
                            values.append((captured, documented_address, wire_address, int(response.registers[0]), 'ok', response_ms, None))
                    except Exception as exc:
                        values.append((captured, documented_address, wire_address, None, 'error', None, f'{type(exc).__name__}: {exc}'))
                    if self.config.pause_seconds > 0:
                        time.sleep(self.config.pause_seconds)
        except Exception as exc:
            connection_error = f'{type(exc).__name__}: {exc}'
        finally:
            client.close()

        finished = utc_now()
        success_count = sum(value[4] == 'ok' for value in values)
        with sqlite3.connect(self.path) as connection:
            connection.execute(
                """INSERT INTO exploration_runs
                (started_at_utc, finished_at_utc, host, port, device_id,
                 function_code, range_text, request_count, success_count,
                 error_count, connection_state, error_text)
                VALUES (?, ?, ?, ?, ?, 4, ?, ?, ?, ?, ?, ?)""",
                (
                    started, finished, self.config.host, self.config.port,
                    self.config.device_id,
                    ','.join(f'{start}-{end}' for start, end in self.config.ranges),
                    len(requests), success_count, len(values) - success_count,
                    'connected' if connected else 'offline', connection_error,
                ),
            )
            run_id = int(connection.execute('SELECT last_insert_rowid()').fetchone()[0])
            connection.executemany(
                """INSERT INTO exploration_values
                (run_id, captured_at_utc, documented_address, wire_address,
                 function_code, raw_word, status, response_ms, error_text)
                VALUES (?, ?, ?, ?, 4, ?, ?, ?, ?)""",
                [(run_id, *value) for value in values],
            )
        return {
            'run_id': run_id,
            'connected': connected,
            'request_count': len(requests),
            'success_count': success_count,
            'error_count': len(values) - success_count,
            'error_text': connection_error,
        }

    def run(self) -> None:
        deadline = time.monotonic() + max(0.0, self.config.duration_seconds)
        pass_number = 0
        while True:
            pass_number += 1
            result = self.scan_once()
            print(
                f"exploration {pass_number}: run={result['run_id']} "
                f"connected={result['connected']} requests={result['request_count']} "
                f"ok={result['success_count']} errors={result['error_count']}",
                flush=True,
            )
            if not result['connected']:
                print('Stopping after connection failure; retry manually after restoring the controller network.', flush=True)
                break
            if self.config.duration_seconds <= 0 or time.monotonic() >= deadline:
                break
            if self.config.interval_seconds > 0:
                time.sleep(self.config.interval_seconds)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='169.254.1.3')
    parser.add_argument('--port', type=int, default=502)
    parser.add_argument('--device-id', type=int, default=1)
    parser.add_argument('--database', default='data/register_exploration.sqlite3')
    parser.add_argument('--ranges', default='50001-50165,53001-53258')
    parser.add_argument('--duration', type=float, default=300.0)
    parser.add_argument('--interval', type=float, default=0.0)
    parser.add_argument('--pause', type=float, default=0.05)
    args = parser.parse_args()
    config = ExploreConfig(
        host=args.host,
        port=args.port,
        device_id=args.device_id,
        pause_seconds=max(0.0, args.pause),
        interval_seconds=max(0.0, args.interval),
        duration_seconds=max(0.0, args.duration),
        ranges=parse_ranges(args.ranges),
    )
    request_count = sum(end - start + 1 for start, end in config.ranges)
    print(f"Raw input exploration: {request_count} addresses per pass; database={args.database}", flush=True)
    InputRangeExplorer(args.database, config=config).run()


if __name__ == '__main__':
    main()
