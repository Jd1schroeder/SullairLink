"""Background, read-only Modbus collector for SullairLink."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import threading
import time
from typing import Any, Callable, Literal

from pymodbus.client import ModbusTcpClient

from sullairlink.registers.catalog import RegisterDefinition, get_register
from sullairlink.storage.database import RegisterObservation, SullairDatabase, utc_now


# Shared with live register previews so only one Modbus transaction at a time
# reaches the controller from this process.
modbus_lock = threading.Lock()


Field = tuple[str, str]
DefinitionField = tuple[str, str, RegisterDefinition]
RegisterBatch = tuple[int, int, list[DefinitionField]]


@dataclass(frozen=True, slots=True)
class PilotTelemetryPoint:
    """One selected register and its dashboard presentation metadata."""

    dashboard_key: str
    register_key: str
    poll_group: Literal["process_status", "counter"]
    display_group: Literal["context", "metric", "counter"]
    display_label: str


# The single runtime selection for the one-compressor pilot. Polling, catalog
# annotations, and overview cards are all derived from this declaration.
PILOT_TELEMETRY: tuple[PilotTelemetryPoint, ...] = (
    PilotTelemetryPoint("fault", "fault", "process_status", "context", "Active fault"),
    PilotTelemetryPoint("mode", "mode", "process_status", "context", "Operating mode"),
    PilotTelemetryPoint("state", "state", "process_status", "context", "Operating state"),
    PilotTelemetryPoint("sump", "sump_pressure", "process_status", "metric", "Sump pressure"),
    PilotTelemetryPoint("discharge", "package_discharge_pressure", "process_status", "metric", "Package discharge pressure"),
    PilotTelemetryPoint("oil", "oil_pressure", "process_status", "metric", "Oil pressure"),
    PilotTelemetryPoint("network", "network_pressure", "process_status", "metric", "Network pressure"),
    PilotTelemetryPoint("temperature", "discharge_temperature", "process_status", "metric", "Discharge temperature"),
    PilotTelemetryPoint("power", "package_power", "process_status", "metric", "Package power"),
    PilotTelemetryPoint("current", "package_current", "process_status", "metric", "Package current"),
    PilotTelemetryPoint("delivery", "delivery_percentage", "process_status", "metric", "Delivery percentage"),
    PilotTelemetryPoint("airflow", "air_delivery", "process_status", "metric", "Air delivery"),
    PilotTelemetryPoint("machine_hours", "machine_powered_time", "counter", "counter", "Machine powered"),
    PilotTelemetryPoint("enabled_hours", "compressor_enabled_time", "counter", "counter", "Compressor enabled"),
    PilotTelemetryPoint("run_hours", "motor_running_time", "counter", "counter", "Motor running"),
    PilotTelemetryPoint("loaded_hours", "compressor_loaded_time", "counter", "counter", "Compressor loaded"),
    PilotTelemetryPoint("full_load_hours", "full_load_time", "counter", "counter", "Full load"),
    PilotTelemetryPoint("starts", "motor_starts", "counter", "counter", "Motor starts"),
    PilotTelemetryPoint("cycles", "load_cycles", "counter", "counter", "Load cycles"),
)

LIVE_FIELDS: list[Field] = [
    (point.dashboard_key, point.register_key)
    for point in PILOT_TELEMETRY
    if point.poll_group == "process_status"
]
COUNTER_FIELDS: list[Field] = [
    (point.dashboard_key, point.register_key)
    for point in PILOT_TELEMETRY
    if point.poll_group == "counter"
]

ACKNOWLEDGED_EXPORT_RETENTION_DAYS = 30
HISTORY_ROLLUP_BUCKETS_PER_CLEANUP = 100
HISTORY_PURGE_ROWS_PER_TABLE = 5000


@dataclass(frozen=True, slots=True)
class CollectorConfig:
    host: str = "169.254.1.3"
    port: int = 502
    device_id: int = 1
    compressor_name: str = "Sullair SN5509V"
    compressor_model: str = "SN5509V 75 AC"
    compressor_serial_number: str = "202202090013"
    fast_interval_seconds: float = 30.0
    counter_interval_seconds: float = 300.0
    timeout_seconds: float = 2.0
    history_interval_seconds: float = 30.0
    history_raw_days: int = 30
    history_retention_days: int = 365


class PollingCollector:
    """Collect live values in the background and persist completed batches."""

    def __init__(
        self,
        database: SullairDatabase,
        *,
        config: CollectorConfig | None = None,
        client_factory: Callable[..., Any] = ModbusTcpClient,
        export_enqueue: Callable[..., Any] | None = None,
    ):
        self.database = database
        self.config = config or CollectorConfig()
        self.client_factory = client_factory
        self.export_enqueue = export_enqueue
        self.compressor_id: int | None = None
        self.catalog_version: str | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._snapshot_lock = threading.RLock()
        self._runtime_settings: dict[str, float | int] = {
            "fast_interval_seconds": float(self.config.fast_interval_seconds),
            "counter_interval_seconds": float(self.config.counter_interval_seconds),
            "timeout_seconds": float(self.config.timeout_seconds),
            "history_interval_seconds": float(self.config.history_interval_seconds),
            "history_raw_days": int(self.config.history_raw_days),
            "history_retention_days": int(self.config.history_retention_days),
        }
        self._last_history_recorded_at: dict[str, float] = {}
        self._last_history_connection_state: dict[str, bool] = {}
        self._last_retention_purge_at = 0.0
        self._last_export_purge_at = 0.0
        self._snapshot: dict[str, Any] = {
            "connected": False,
            "time": None,
            "values": {},
            "counters": {},
            "warnings": {},
            "polls": {
                "process_status": {"connected": False, "time": None, "error": None},
                "counters": {"connected": False, "time": None, "error": None},
                "warnings": {"connected": False, "time": None, "error": None},
            },
            "collector": {
                "running": False,
                "recording_enabled": True,
                "errors": {},
                "fast_interval_seconds": self.config.fast_interval_seconds,
                "counter_interval_seconds": self.config.counter_interval_seconds,
                "history_interval_seconds": self.config.history_interval_seconds,
                "history_raw_days": self.config.history_raw_days,
            },
        }

    def prepare_storage(self) -> None:
        self.database.initialize()
        self.catalog_version = self.database.sync_catalog()
        self.compressor_id = self.database.ensure_compressor(
            name=self.config.compressor_name,
            host=self.config.host,
            port=self.config.port,
            device_id=self.config.device_id,
            model=self.config.compressor_model,
            serial_number=self.config.compressor_serial_number,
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

    def collection_settings(self) -> dict[str, float | int | bool]:
        """Return safe runtime collection settings for the local dashboard."""

        with self._snapshot_lock:
            return {
                **self._runtime_settings,
                "recording_enabled": bool(self._snapshot["collector"]["recording_enabled"]),
            }

    def set_collection_settings(self, *, fast_interval_seconds: float | None = None,
                                counter_interval_seconds: float | None = None,
                                timeout_seconds: float | None = None,
                                history_interval_seconds: float | None = None,
                                history_raw_days: int | None = None,
                                history_retention_days: int | None = None) -> dict[str, float | int | bool]:
        """Update bounded runtime settings without changing controller configuration."""

        with self._snapshot_lock:
            if fast_interval_seconds is not None:
                self._runtime_settings["fast_interval_seconds"] = min(60.0, max(1.0, float(fast_interval_seconds)))
            if counter_interval_seconds is not None:
                self._runtime_settings["counter_interval_seconds"] = min(3600.0, max(10.0, float(counter_interval_seconds)))
            if timeout_seconds is not None:
                self._runtime_settings["timeout_seconds"] = min(10.0, max(0.5, float(timeout_seconds)))
            if history_interval_seconds is not None:
                self._runtime_settings["history_interval_seconds"] = min(
                    3600.0, max(10.0, float(history_interval_seconds))
                )
            if history_raw_days is not None:
                self._runtime_settings["history_raw_days"] = min(
                    3650, max(1, int(history_raw_days))
                )
            if history_retention_days is not None:
                self._runtime_settings["history_retention_days"] = min(
                    3650, max(1, int(history_retention_days))
                )
            self._snapshot["collector"].update(self._runtime_settings)
        return self.collection_settings()

    def _run(self) -> None:
        next_fast = 0.0
        next_counters = 0.0
        while not self._stop_event.is_set():
            now = time.monotonic()
            settings = self.collection_settings()
            if now >= next_fast:
                self._collect_safely("process_status", self._collect_fast)
                next_fast = time.monotonic() + float(settings["fast_interval_seconds"])
            if now >= next_counters:
                self._collect_safely("counters", self._collect_counters)
                next_counters = time.monotonic() + float(settings["counter_interval_seconds"])
            wait_seconds = max(0.05, min(next_fast, next_counters) - time.monotonic())
            self._stop_event.wait(wait_seconds)

    def _collect_safely(self, poll_group: str, collect: Callable[[], None]) -> None:
        """Keep one failed cycle from terminating the background collector."""

        try:
            collect()
        except Exception as exc:
            with self._snapshot_lock:
                errors = self._snapshot["collector"].setdefault("errors", {})
                errors[poll_group] = f"{type(exc).__name__}: {exc}"
                self._snapshot["collector"]["error_at"] = utc_now()
        else:
            with self._snapshot_lock:
                errors = self._snapshot["collector"].setdefault("errors", {})
                errors.pop(poll_group, None)

    def _client(self):
        # Create a fresh session for each poll. Some Sullair controllers or
        # inline Ethernet adapters do not reliably support a long-lived or
        # reused Modbus TCP session. This also matches the original working
        # laptop behavior and guarantees that every poll releases its socket.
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
        warning_error: str | None = None
        warnings: dict[str, dict[str, Any]] | None = None
        started = utc_now()
        with modbus_lock:
            client = None
            try:
                client = self._client()
                if not client.connect():
                    poll_error = "TCP connection failed"
                    warning_error = poll_error
                else:
                    connected = True
                    results, observations = self._read_fields_batched(
                        client, LIVE_FIELDS, counter=False
                    )
                    try:
                        # Warning bits are live status, not numeric history or
                        # delivery telemetry. One contiguous read serves A-H.
                        warnings = self._read_warning_fields(client)
                    except Exception as exc:
                        warning_error = f"{type(exc).__name__}: {exc}"
            except Exception as exc:
                poll_error = f"{type(exc).__name__}: {exc}"
                warning_error = warning_error or poll_error
            finally:
                if client is not None:
                    client.close()
        self._record_and_update(
            poll_group="fast",
            started=started,
            connected=connected,
            poll_error=poll_error,
            observations=observations,
            values=results,
            warnings=warnings,
            warning_error=warning_error,
        )

    def _read_warning_fields(self, client: Any) -> dict[str, dict[str, Any]]:
        """Read the eight contiguous warning words without recording history."""

        definitions = [get_register(f"warning_group_{index}") for index in range(1, 9)]
        first_address = definitions[0].wire_address
        response = client.read_input_registers(
            address=first_address,
            count=len(definitions),
            device_id=self.config.device_id,
        )
        raw_words = list(response.registers) if not response.isError() else []
        if response.isError() or len(raw_words) != len(definitions):
            raise ValueError("warning block read returned an error or short response")
        return {
            definition.key: {
                "register": definition.address,
                "raw": raw,
                "decoded": definition.decode([raw]),
            }
            for definition, raw in zip(definitions, raw_words)
        }

    def _collect_counters(self) -> None:
        results: dict[str, dict[str, Any]] = {}
        observations: list[RegisterObservation] = []
        connected = False
        poll_error: str | None = None
        started = utc_now()
        with modbus_lock:
            client = None
            try:
                client = self._client()
                if not client.connect():
                    poll_error = "TCP connection failed"
                else:
                    connected = True
                    results, observations = self._read_fields_batched(
                        client, COUNTER_FIELDS, counter=True
                    )
            except Exception as exc:
                poll_error = f"{type(exc).__name__}: {exc}"
            finally:
                if client is not None:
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

    def _read_fields_batched(
        self,
        client: Any,
        fields: list[Field],
        *,
        counter: bool,
    ) -> tuple[dict[str, dict[str, Any]], list[RegisterObservation]]:
        """Read compatible input-register fields in bounded contiguous batches.

        The controller is treated conservatively: a failed or short batch falls
        back to the existing one-register reads. This keeps the application
        read-only and compatible with controllers that reject sparse ranges.
        """

        definitions: list[DefinitionField] = [
            (dashboard_key, register_key, get_register(register_key))
            for dashboard_key, register_key in fields
        ]
        definitions.sort(key=lambda item: item[2].wire_address)
        batches: list[RegisterBatch] = []
        current: list[DefinitionField] = []
        start: int | None = None
        end: int | None = None
        for item in definitions:
            definition = item[2]
            item_start = definition.wire_address
            item_end = item_start + definition.width - 1
            should_split = False
            if current:
                assert start is not None
                should_split = (
                    item_end - start + 1 > 120
                    or definition.function_code != 4
                )
            if should_split:
                assert start is not None and end is not None
                batches.append((start, end, current))
                current = []
                start = end = None
            if not current:
                start = item_start
            current.append(item)
            end = item_end if end is None else max(end, item_end)
        if current:
            assert start is not None and end is not None
            batches.append((start, end, current))

        results: dict[str, dict[str, Any]] = {}
        observations: list[RegisterObservation] = []
        for batch_start, batch_end, batch in batches:
            count = batch_end - batch_start + 1
            started = time.perf_counter()
            try:
                response = client.read_input_registers(
                    address=batch_start,
                    count=count,
                    device_id=self.config.device_id,
                )
                raw_words = list(response.registers) if not response.isError() else []
                if response.isError() or len(raw_words) < count:
                    raise ValueError("batch read returned an error or short response")
                response_ms = int((time.perf_counter() - started) * 1000)
                for dashboard_key, register_key, definition in batch:
                    offset = definition.wire_address - batch_start
                    words = raw_words[offset:offset + definition.width]
                    if counter:
                        result, observation = self._decode_counter(
                            definition, words, response_ms
                        )
                    else:
                        result, observation = self._decode_live(
                            definition, words, response_ms
                        )
                    results[dashboard_key] = result
                    observations.append(observation)
            except Exception:
                for dashboard_key, register_key, _definition in batch:
                    if counter:
                        result, observation = self._read_counter(client, register_key)
                    else:
                        result, observation = self._read_one(client, register_key)
                    results[dashboard_key] = result
                    observations.append(observation)
        return results, observations

    def _read_one(
        self,
        client: Any,
        register_key: str,
    ) -> tuple[dict[str, Any], RegisterObservation]:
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
            return self._decode_live(definition, raw_words, response_ms, register_key)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            return (
                {"register": definition.address, "value": None, "unit": definition.unit or "", "verified": False, "error": error},
                RegisterObservation(register_key=register_key, unit=definition.unit, status="error", error_text=error),
            )

    def _read_counter(
        self,
        client: Any,
        register_key: str,
    ) -> tuple[dict[str, Any], RegisterObservation]:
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
            return self._decode_counter(definition, raw_words, response_ms, register_key)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            return (
                {"register": definition.address, "value": None, "unit": "", "verified": True, "error": error},
                RegisterObservation(register_key=register_key, unit=definition.unit, status="error", error_text=error),
            )

    def _decode_live(
        self,
        definition: RegisterDefinition,
        raw_words: list[int],
        response_ms: int,
        register_key: str | None = None,
    ) -> tuple[dict[str, Any], RegisterObservation]:
        register_key = register_key or definition.key
        decoded = definition.decode(raw_words)
        value = raw_words[0] if isinstance(decoded, dict) else decoded
        result: dict[str, Any] = {
            "register": definition.address,
            "value": value,
            "unit": definition.unit or "",
            "verified": definition.scale != 1.0,
            "raw": raw_words[0] if definition.width == 1 else raw_words,
        }
        if isinstance(decoded, dict):
            result["decoded"] = decoded
        decoded_text = decoded.get("label") if isinstance(decoded, dict) else None
        if not isinstance(decoded_text, str):
            decoded_text = None
        observation = RegisterObservation(
            register_key=register_key,
            raw_words=tuple(raw_words),
            decoded_numeric=decoded if isinstance(decoded, (int, float)) else None,
            decoded_text=decoded_text,
            decoded_json=decoded if isinstance(decoded, dict) else None,
            unit=definition.unit,
            response_ms=response_ms,
        )
        return result, observation

    def _decode_counter(
        self,
        definition: RegisterDefinition,
        raw_words: list[int],
        response_ms: int,
        register_key: str | None = None,
    ) -> tuple[dict[str, Any], RegisterObservation]:
        register_key = register_key or definition.key
        decoded = definition.decode(raw_words)
        if not isinstance(decoded, (int, float)):
            raise ValueError(f"{definition.key} decoded to a non-numeric value")
        total = int(decoded)
        if definition.unit == "minutes":
            display_value = f"{total // 60:,}:{total % 60:02d}"
            note = "Hours:minutes - controller counter"
        else:
            display_value = f"{total:,}"
            note = "Controller counter"
        result: dict[str, Any] = {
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
        warnings: dict[str, dict[str, Any]] | None = None,
        warning_error: str | None = None,
    ) -> None:
        if self.compressor_id is None or self.catalog_version is None:
            raise RuntimeError("Collector storage has not been prepared")
        finished = utc_now()
        poll_key = "process_status" if poll_group == "fast" else "counters"
        with self._snapshot_lock:
            recording_enabled = self._snapshot["collector"]["recording_enabled"]
            if values:
                self._snapshot["values"].update(values)
            if counters:
                self._snapshot["counters"].update(counters)
            if warnings is not None:
                self._snapshot["warnings"] = warnings
            if poll_group == "fast":
                self._snapshot["polls"]["warnings"].update(
                    {
                        "connected": connected and warning_error is None,
                        "time": finished,
                        "error": warning_error,
                    }
                )
            self._snapshot["polls"][poll_key].update(
                {"connected": connected, "time": finished, "error": poll_error}
            )
            # Preserve the original top-level fields as process/status health
            # for clients that predate the per-group status object.
            if poll_key == "process_status":
                self._snapshot["connected"] = connected
                self._snapshot["time"] = finished
                self._snapshot["error"] = poll_error
            self._snapshot["last_poll_group"] = poll_group
        if self._history_is_due(poll_group=poll_group, connected=connected):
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
            if self.export_enqueue and ((connected and observations) or not connected):
                try:
                    self.export_enqueue(
                        compressor_id=self.compressor_id,
                        poll_group=poll_group,
                        connection_state="connected" if connected else "offline",
                        observations=observations,
                        started_at_utc=started,
                        finished_at_utc=finished,
                        error_text=poll_error,
                    )
                except Exception as exc:
                    with self._snapshot_lock:
                        self._snapshot["delivery_error"] = f"{type(exc).__name__}: {exc}"
        self._purge_history_if_due()
        self._purge_acknowledged_exports_if_due()

    def _history_is_due(self, *, poll_group: str, connected: bool) -> bool:
        """Throttle durable history independently from live display polling."""

        interval = float(self.collection_settings()["history_interval_seconds"])
        now = time.monotonic()
        previous = self._last_history_recorded_at.get(poll_group)
        previous_connection = self._last_history_connection_state.get(poll_group)
        due = (
            interval <= 0
            or previous is None
            or now - previous >= interval
            or previous_connection is not None and previous_connection != connected
        )
        if due:
            self._last_history_recorded_at[poll_group] = now
            self._last_history_connection_state[poll_group] = connected
        return due

    def _purge_history_if_due(self) -> None:
        """Keep the local database within the configured retention window."""

        now = time.monotonic()
        if now - self._last_retention_purge_at < 3600.0:
            return
        retention_days = int(self.collection_settings()["history_retention_days"])
        raw_days = min(
            int(self.collection_settings()["history_raw_days"]),
            retention_days,
        )
        raw_cutoff = (
            datetime.now(timezone.utc) - timedelta(days=raw_days)
        ).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        cutoff = (
            datetime.now(timezone.utc) - timedelta(days=retention_days)
        ).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        self.database.rollup_numeric_history_before(
            compressor_id=self.compressor_id or 0,
            before_utc=raw_cutoff,
            bucket_seconds=3600,
            limit=HISTORY_ROLLUP_BUCKETS_PER_CLEANUP,
        )
        self.database.purge_history_before(
            compressor_id=self.compressor_id or 0,
            before_utc=cutoff,
            raw_before_utc=raw_cutoff,
            limit=HISTORY_PURGE_ROWS_PER_TABLE,
        )
        self._last_retention_purge_at = now

    def _purge_acknowledged_exports_if_due(self) -> None:
        """Bound local outbox storage without discarding undelivered events."""

        now = time.monotonic()
        if now - self._last_export_purge_at < 3600.0:
            return
        if self.compressor_id is None:
            return
        cutoff = (
            datetime.now(timezone.utc)
            - timedelta(days=ACKNOWLEDGED_EXPORT_RETENTION_DAYS)
        ).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        self.database.purge_acknowledged_exports_before(
            compressor_id=self.compressor_id,
            before_utc=cutoff,
        )
        self._last_export_purge_at = now


__all__ = [
    "COUNTER_FIELDS",
    "CollectorConfig",
    "LIVE_FIELDS",
    "PILOT_TELEMETRY",
    "PollingCollector",
    "modbus_lock",
]
