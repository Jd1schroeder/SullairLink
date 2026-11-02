"""Background, read-only Modbus collector for SullairLink."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
import threading
import time
from typing import Callable, Any

from pymodbus.client import ModbusTcpClient

from sullairlink.registers.catalog import get_register
from sullairlink.storage.database import RegisterObservation, SullairDatabase, utc_now


# Shared with on-demand dashboard reads so only one Modbus transaction stream
# can use the controller at a time.
modbus_lock = threading.Lock()


LIVE_FIELDS = [
    ("fault", "fault"),
    ("mode", "mode"),
    ("state", "state"),
    ("sump", "sump_pressure"),
    ("discharge", "package_discharge_pressure"),
    ("oil", "oil_pressure"),
    ("network", "network_pressure"),
    ("temperature", "discharge_temperature"),
    ("power", "package_power"),
    ("current", "package_current"),
    ("vfd_power", "vfd_power"),
    ("vfd_current", "vfd_motor_current"),
    ("vfd_motor_speed", "vfd_motor_speed"),
    ("vfd_drive_temperature", "vfd_drive_temperature"),
    ("vfd_dc_link_voltage", "vfd_dc_link_voltage"),
    ("vfd_temperature_protection", "vfd_motor_temperature_protection"),
    ("vfd_pressure", "vfd_pressure"),
    ("vfd_status_53097", "vfd_status_53097"),
    ("vfd_status_53098", "vfd_status_53098"),
    ("vfd_frequency", "vfd_frequency"),
    ("ws_state", "ws_state"),
    ("ws_vfd_power", "ws_vfd_power"),
    ("ws_vfd_actual_percentage", "ws_vfd_actual_percentage"),
    ("ws_vfd_actual_frequency", "ws_vfd_actual_frequency"),
    ("ws_vfd_actual_speed", "ws_vfd_actual_speed"),
    ("ws_vfd_motor_current", "ws_vfd_motor_current"),
    ("ws_vfd_unit_temperature", "ws_vfd_unit_temperature"),
    ("ws_vfd_motor_temperature", "ws_vfd_motor_temperature"),
    ("ws_vfd_dc_link_voltage", "ws_vfd_dc_link_voltage"),
    ("delivery", "delivery_percentage"),
    ("airflow", "air_delivery"),
]

COUNTER_FIELDS = [
    ("machine_hours", "machine_powered_time"),
    ("enabled_hours", "compressor_enabled_time"),
    ("run_hours", "motor_running_time"),
    ("loaded_hours", "compressor_loaded_time"),
    ("full_load_hours", "full_load_time"),
    ("starts", "motor_starts"),
    ("cycles", "load_cycles"),
]


@dataclass(frozen=True, slots=True)
class CollectorConfig:
    host: str = "169.254.1.3"
    port: int = 502
    device_id: int = 1
    fast_interval_seconds: float = 5.0
    counter_interval_seconds: float = 60.0
    timeout_seconds: float = 2.0


class PollingCollector:
    """Collect live values in the background and persist completed batches."""

    def __init__(
        self,
        database: SullairDatabase,
        *,
        config: CollectorConfig | None = None,
        client_factory: Callable[..., Any] = ModbusTcpClient,
    ):
        self.database = database
        self.config = config or CollectorConfig()
        self.client_factory = client_factory
        self.compressor_id: int | None = None
        self.catalog_version: str | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._snapshot_lock = threading.RLock()
        self._runtime_settings = {
            "fast_interval_seconds": float(self.config.fast_interval_seconds),
            "counter_interval_seconds": float(self.config.counter_interval_seconds),
            "timeout_seconds": float(self.config.timeout_seconds),
        }
        self._snapshot: dict[str, Any] = {
            "connected": False,
            "time": utc_now(),
            "values": {},
            "counters": {},
            "collector": {
                "running": False,
                "recording_enabled": True,
                "fast_interval_seconds": self.config.fast_interval_seconds,
                "counter_interval_seconds": self.config.counter_interval_seconds,
            },
        }

    def prepare_storage(self) -> None:
        self.database.initialize()
        self.catalog_version = self.database.sync_catalog()
        self.compressor_id = self.database.ensure_compressor(
            host=self.config.host,
            port=self.config.port,
            device_id=self.config.device_id,
        )

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self.prepare_storage()
        self._stop_event.clear()
        with self._snapshot_lock:
            self._snapshot["collector"]["running"] = True
        self._thread = threading.Thread(
            target=self._run,
            name="sullairlink-collector",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        with self._snapshot_lock:
            self._snapshot["collector"]["running"] = False

    def snapshot(self) -> dict[str, Any]:
        with self._snapshot_lock:
            return deepcopy(self._snapshot)

    def set_recording_enabled(self, enabled: bool) -> bool:
        """Enable or disable history writes while keeping live polling active."""

        enabled = bool(enabled)
        with self._snapshot_lock:
            self._snapshot["collector"]["recording_enabled"] = enabled
        return enabled

    def collection_settings(self) -> dict[str, float | bool]:
        """Return safe runtime collection settings for the local dashboard."""

        with self._snapshot_lock:
            return {
                **self._runtime_settings,
                "recording_enabled": bool(self._snapshot["collector"]["recording_enabled"]),
            }

    def set_collection_settings(self, *, fast_interval_seconds: float | None = None,
                                counter_interval_seconds: float | None = None,
                                timeout_seconds: float | None = None) -> dict[str, float | bool]:
        """Update bounded runtime settings without changing controller configuration."""

        with self._snapshot_lock:
            if fast_interval_seconds is not None:
                self._runtime_settings["fast_interval_seconds"] = min(60.0, max(1.0, float(fast_interval_seconds)))
            if counter_interval_seconds is not None:
                self._runtime_settings["counter_interval_seconds"] = min(3600.0, max(10.0, float(counter_interval_seconds)))
            if timeout_seconds is not None:
                self._runtime_settings["timeout_seconds"] = min(10.0, max(0.5, float(timeout_seconds)))
            self._snapshot["collector"].update(self._runtime_settings)
        return self.collection_settings()

    def _run(self) -> None:
        next_fast = 0.0
        next_counters = 0.0
        while not self._stop_event.is_set():
            now = time.monotonic()
            settings = self.collection_settings()
            if now >= next_fast:
                self._collect_fast()
                next_fast = time.monotonic() + float(settings["fast_interval_seconds"])
            if now >= next_counters:
                self._collect_counters()
                next_counters = time.monotonic() + float(settings["counter_interval_seconds"])
            wait_seconds = max(0.05, min(next_fast, next_counters) - time.monotonic())
            self._stop_event.wait(wait_seconds)

    def _client(self):
        return self.client_factory(
            host=self.config.host,
            port=self.config.port,
            timeout=float(self.collection_settings()["timeout_seconds"]),
            retries=0,
        )

    def _collect_fast(self) -> None:
        results: dict[str, dict[str, Any]] = {}
        observations: list[RegisterObservation] = []
        connected = False
        poll_error: str | None = None
        started = utc_now()
        with modbus_lock:
            client = self._client()
            try:
                if not client.connect():
                    poll_error = "TCP connection failed"
                else:
                    connected = True
                    for dashboard_key, register_key in LIVE_FIELDS:
                        result, observation = self._read_one(client, register_key)
                        results[dashboard_key] = result
                        observations.append(observation)
            except Exception as exc:
                poll_error = f"{type(exc).__name__}: {exc}"
            finally:
                client.close()
        self._record_and_update(
            poll_group="fast",
            started=started,
            connected=connected,
            poll_error=poll_error,
            observations=observations,
            values=results,
        )

    def _collect_counters(self) -> None:
        results: dict[str, dict[str, Any]] = {}
        observations: list[RegisterObservation] = []
        connected = False
        poll_error: str | None = None
        started = utc_now()
        with modbus_lock:
            client = self._client()
            try:
                if not client.connect():
                    poll_error = "TCP connection failed"
                else:
                    connected = True
                    for dashboard_key, register_key in COUNTER_FIELDS:
                        result, observation = self._read_counter(client, register_key)
                        results[dashboard_key] = result
                        observations.append(observation)
            except Exception as exc:
                poll_error = f"{type(exc).__name__}: {exc}"
            finally:
                client.close()

        run = results.get("run_hours", {}).get("raw")
        loaded = results.get("loaded_hours", {}).get("raw")
        if run and run > 0 and loaded is not None:
            results["loaded_ratio"] = {
                "value": round(loaded / run * 100, 1),
                "unit": "%",
                "note": "Historical loaded / running minutes",
            }
            if loaded <= run:
                unloaded = run - loaded
                results["unloaded_hours"] = {
                    "value": f"{unloaded // 60:,}:{unloaded % 60:02d}",
                    "unit": "",
                    "note": "Derived hours:minutes",
                }
        self._record_and_update(
            poll_group="counters",
            started=started,
            connected=connected,
            poll_error=poll_error,
            observations=observations,
            counters=results,
        )

    def _read_one(self, client: Any, register_key: str):
        definition = get_register(register_key)
        started = time.perf_counter()
        try:
            response = client.read_input_registers(
                address=definition.wire_address,
                count=definition.width,
                device_id=self.config.device_id,
            )
            response_ms = int((time.perf_counter() - started) * 1000)
            if response.isError():
                error = str(response)
                return (
                    {"register": definition.address, "value": None, "unit": definition.unit or "", "verified": False, "error": error},
                    RegisterObservation(register_key=register_key, unit=definition.unit, status="error", error_text=error, response_ms=response_ms),
                )
            raw_words = list(response.registers)
            decoded = definition.decode(raw_words)
            value = raw_words[0] if isinstance(decoded, dict) else decoded
            result = {
                "register": definition.address,
                "value": value,
                "unit": definition.unit or "",
                "verified": definition.scale != 1.0,
                "raw": raw_words[0] if definition.width == 1 else raw_words,
            }
            if isinstance(decoded, dict):
                result["decoded"] = decoded
            observation = RegisterObservation(
                register_key=register_key,
                raw_words=tuple(raw_words),
                decoded_numeric=decoded if isinstance(decoded, (int, float)) else None,
                decoded_text=decoded.get("label") if isinstance(decoded, dict) else None,
                decoded_json=decoded if isinstance(decoded, dict) else None,
                unit=definition.unit,
                response_ms=response_ms,
            )
            return result, observation
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            return (
                {"register": definition.address, "value": None, "unit": definition.unit or "", "verified": False, "error": error},
                RegisterObservation(register_key=register_key, unit=definition.unit, status="error", error_text=error),
            )

    def _read_counter(self, client: Any, register_key: str):
        definition = get_register(register_key)
        started = time.perf_counter()
        try:
            response = client.read_input_registers(
                address=definition.wire_address,
                count=definition.width,
                device_id=self.config.device_id,
            )
            response_ms = int((time.perf_counter() - started) * 1000)
            if response.isError():
                error = str(response)
                return (
                    {"register": definition.address, "value": None, "unit": "", "verified": True, "error": error},
                    RegisterObservation(register_key=register_key, unit=definition.unit, status="error", error_text=error, response_ms=response_ms),
                )
            raw_words = list(response.registers)
            total = definition.decode(raw_words)
            if definition.unit == "minutes":
                display_value = f"{total // 60:,}:{total % 60:02d}"
                note = "Hours:minutes - controller counter"
            else:
                display_value = f"{total:,}"
                note = "Controller counter"
            result = {
                "register": definition.address,
                "value": display_value,
                "unit": "",
                "verified": True,
                "raw": total,
                "raw_words": raw_words,
                "note": note,
            }
            return result, RegisterObservation(
                register_key=register_key,
                raw_words=tuple(raw_words),
                decoded_numeric=total,
                unit=definition.unit,
                response_ms=response_ms,
            )
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            return (
                {"register": definition.address, "value": None, "unit": "", "verified": True, "error": error},
                RegisterObservation(register_key=register_key, unit=definition.unit, status="error", error_text=error),
            )

    def _record_and_update(
        self,
        *,
        poll_group: str,
        started: str,
        connected: bool,
        poll_error: str | None,
        observations: list[RegisterObservation],
        values: dict[str, dict[str, Any]] | None = None,
        counters: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        if self.compressor_id is None or self.catalog_version is None:
            raise RuntimeError("Collector storage has not been prepared")
        finished = utc_now()
        with self._snapshot_lock:
            recording_enabled = self._snapshot["collector"]["recording_enabled"]
            if values:
                self._snapshot["values"].update(values)
            if counters:
                self._snapshot["counters"].update(counters)
            self._snapshot["connected"] = connected
            self._snapshot["time"] = finished
            self._snapshot["error"] = poll_error
            self._snapshot["last_poll_group"] = poll_group
        if recording_enabled:
            self.database.record_poll(
                compressor_id=self.compressor_id,
                catalog_version=self.catalog_version,
                poll_group=poll_group,
                source="scheduled",
                connection_state="connected" if connected else "offline",
                observations=observations,
                started_at_utc=started,
                finished_at_utc=finished,
                error_text=poll_error,
            )


__all__ = [
    "COUNTER_FIELDS",
    "CollectorConfig",
    "LIVE_FIELDS",
    "PollingCollector",
    "modbus_lock",
]
