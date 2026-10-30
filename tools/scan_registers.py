"""Read-only register discovery scanner for SullairLink.

The scanner polls every catalog definition whose Modbus function code is
validated (input registers by default, plus holding registers when explicitly
requested). Unknown log/register sections are skipped rather than guessed.
Each completed pass is written to the normal SQLite observation tables with
source ``scan`` so it can be compared with HMI photographs and timestamps.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import time
from typing import Any, Callable

from pymodbus.client import ModbusTcpClient

from sullairlink.registers.catalog import ALL_REGISTERS, RegisterDefinition
from sullairlink.storage.database import RegisterObservation, SullairDatabase, utc_now


READ_INPUT_REGISTERS = 4
READ_HOLDING_REGISTERS = 3


@dataclass(frozen=True, slots=True)
class ScanConfig:
    host: str = "169.254.1.3"
    port: int = 502
    device_id: int = 1
    timeout_seconds: float = 2.0
    pause_seconds: float = 0.05
    interval_seconds: float = 0.0
    duration_seconds: float = 300.0
    include_holding: bool = False


def scan_definitions(
    *,
    include_holding: bool = False,
    definitions: tuple[RegisterDefinition, ...] = ALL_REGISTERS,
) -> tuple[RegisterDefinition, ...]:
    """Return only definitions with a validated read function."""

    allowed = {READ_INPUT_REGISTERS}
    if include_holding:
        allowed.add(READ_HOLDING_REGISTERS)
    return tuple(definition for definition in definitions if definition.function_code in allowed)


class RegisterScanner:
    """Poll catalog registers and persist each pass as a scan poll run."""

    def __init__(
        self,
        database: SullairDatabase,
        *,
        config: ScanConfig | None = None,
        client_factory: Callable[..., Any] = ModbusTcpClient,
        definitions: tuple[RegisterDefinition, ...] = ALL_REGISTERS,
    ):
        self.database = database
        self.config = config or ScanConfig()
        self.client_factory = client_factory
        self.definitions = scan_definitions(
            include_holding=self.config.include_holding,
            definitions=definitions,
        )
        self.catalog_version: str | None = None
        self.compressor_id: int | None = None

    def prepare_storage(self) -> None:
        self.database.initialize()
        self.catalog_version = self.database.sync_catalog()
        self.compressor_id = self.database.ensure_compressor(
            host=self.config.host,
            port=self.config.port,
            device_id=self.config.device_id,
        )

    def scan_once(self) -> dict[str, Any]:
        if self.compressor_id is None or self.catalog_version is None:
            raise RuntimeError("Scanner storage has not been prepared")

        started = utc_now()
        observations: list[RegisterObservation] = []
        connected = False
        poll_error: str | None = None
        client = self.client_factory(
            host=self.config.host,
            port=self.config.port,
            timeout=self.config.timeout_seconds,
            retries=0,
        )
        try:
            if not client.connect():
                poll_error = "TCP connection failed"
            else:
                connected = True
                for definition in self.definitions:
                    observations.append(self._read_one(client, definition))
                    if self.config.pause_seconds > 0:
                        time.sleep(self.config.pause_seconds)
        except Exception as exc:
            poll_error = f"{type(exc).__name__}: {exc}"
        finally:
            client.close()

        finished = utc_now()
        poll_id = self.database.record_poll(
            compressor_id=self.compressor_id,
            catalog_version=self.catalog_version,
            poll_group="scan",
            source="scan",
            connection_state="connected" if connected else "offline",
            observations=observations,
            started_at_utc=started,
            finished_at_utc=finished,
            error_text=poll_error,
        )
        success_count = sum(observation.status == "ok" for observation in observations)
        return {
            "poll_id": poll_id,
            "started_at_utc": started,
            "finished_at_utc": finished,
            "connected": connected,
            "definitions_requested": len(self.definitions),
            "success_count": success_count,
            "error_count": len(observations) - success_count,
            "connection_error": poll_error,
        }

    def run(self) -> None:
        self.prepare_storage()
        deadline = time.monotonic() + max(0.0, self.config.duration_seconds)
        pass_number = 0
        while True:
            pass_number += 1
            result = self.scan_once()
            print(
                f"scan {pass_number}: poll={result['poll_id']} "
                f"connected={result['connected']} "
                f"ok={result['success_count']} errors={result['error_count']}",
                flush=True,
            )
            if self.config.duration_seconds <= 0 or time.monotonic() >= deadline:
                break
            if self.config.interval_seconds > 0:
                time.sleep(self.config.interval_seconds)

    def _read_one(self, client: Any, definition: RegisterDefinition) -> RegisterObservation:
        started = time.perf_counter()
        try:
            if definition.function_code == READ_INPUT_REGISTERS:
                response = client.read_input_registers(
                    address=definition.wire_address,
                    count=definition.width,
                    device_id=self.config.device_id,
                )
            elif definition.function_code == READ_HOLDING_REGISTERS:
                response = client.read_holding_registers(
                    address=definition.wire_address,
                    count=definition.width,
                    device_id=self.config.device_id,
                )
            else:
                raise ValueError(f"Unsupported function code: {definition.function_code}")

            response_ms = int((time.perf_counter() - started) * 1000)
            if response.isError():
                return RegisterObservation(
                    register_key=definition.key,
                    captured_at_utc=utc_now(),
                    unit=definition.unit,
                    status="error",
                    error_text=str(response),
                    response_ms=response_ms,
                )

            raw_words = tuple(response.registers)
            decoded = definition.decode(raw_words)
            return RegisterObservation(
                register_key=definition.key,
                raw_words=raw_words,
                captured_at_utc=utc_now(),
                decoded_numeric=decoded if isinstance(decoded, (int, float)) else None,
                decoded_text=decoded.get("label") if isinstance(decoded, dict) else None,
                decoded_json=decoded if isinstance(decoded, dict) else None,
                unit=definition.unit,
                response_ms=response_ms,
            )
        except Exception as exc:
            return RegisterObservation(
                register_key=definition.key,
                captured_at_utc=utc_now(),
                unit=definition.unit,
                status="error",
                error_text=f"{type(exc).__name__}: {exc}",
            )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="169.254.1.3")
    parser.add_argument("--port", type=int, default=502)
    parser.add_argument("--device-id", type=int, default=1)
    parser.add_argument("--database", default="data/register_scan.sqlite3")
    parser.add_argument("--duration", type=float, default=300.0, help="Seconds to scan; use 0 for one pass")
    parser.add_argument("--interval", type=float, default=0.0, help="Extra pause between scan passes")
    parser.add_argument("--pause", type=float, default=0.05, help="Pause between register requests")
    parser.add_argument("--include-holding", action="store_true", help="Also read documented holding registers")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    config = ScanConfig(
        host=args.host,
        port=args.port,
        device_id=args.device_id,
        pause_seconds=max(0.0, args.pause),
        interval_seconds=max(0.0, args.interval),
        duration_seconds=max(0.0, args.duration),
        include_holding=args.include_holding,
    )
    scanner = RegisterScanner(SullairDatabase(args.database), config=config)
    print(
        f"Read-only scan: {len(scanner.definitions)} definitions; "
        f"duration={config.duration_seconds:g}s; holding={config.include_holding}",
        flush=True,
    )
    scanner.run()


if __name__ == "__main__":
    main()
