"""Durable, disabled-by-default HTTP export for local telemetry."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import os
import ssl
import threading
import time
from typing import Any, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
import uuid

from sullairlink.storage.database import RegisterObservation, SullairDatabase, utc_now


PAYLOAD_SCHEMA = "sullairlink.telemetry.v1"
QUEUE_WARNING_THRESHOLD = 100
QUEUE_RECOVERY_THRESHOLD = 50
MAX_RETRY_SECONDS = 3600
MAX_BATCH_EVENTS = 20
MAX_BATCH_BYTES = 256 * 1024
AUTH_MODES = {"none", "bearer", "api_key"}
HTTP_METHODS = {"POST", "PUT", "PATCH"}


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    value = os.environ.get(name)
    if value is None:
        return default
    return max(minimum, min(maximum, int(value)))


def _env_float(name: str, default: float, minimum: float, maximum: float) -> float:
    value = os.environ.get(name)
    if value is None:
        return default
    return max(minimum, min(maximum, float(value)))


@dataclass(frozen=True, slots=True)
class DeliveryConfig:
    """Locally persisted delivery settings; secrets are never serialized."""

    enabled: bool = False
    url: str = ""
    http_method: str = "POST"
    auth_mode: str = "none"
    bearer_token: str = ""
    api_key_header: str = "X-API-Key"
    api_key: str = ""
    timeout_seconds: float = 10.0
    interval_seconds: float = 30.0
    batch_size: int = 20
    verify_tls: bool = True

    @classmethod
    def from_env(cls) -> "DeliveryConfig":
        auth_mode = os.environ.get("SULLAIRLINK_EXPORT_AUTH_MODE", "none").strip().lower()
        return cls(
            enabled=_env_bool("SULLAIRLINK_EXPORT_ENABLED", False),
            url=os.environ.get("SULLAIRLINK_EXPORT_URL", "").strip(),
            http_method=os.environ.get("SULLAIRLINK_EXPORT_HTTP_METHOD", "POST").strip().upper(),
            auth_mode=auth_mode,
            bearer_token=os.environ.get("SULLAIRLINK_EXPORT_BEARER_TOKEN", ""),
            api_key_header=os.environ.get("SULLAIRLINK_EXPORT_API_KEY_HEADER", "X-API-Key").strip() or "X-API-Key",
            api_key=os.environ.get("SULLAIRLINK_EXPORT_API_KEY", ""),
            timeout_seconds=_env_float("SULLAIRLINK_EXPORT_TIMEOUT_SECONDS", 10.0, 1.0, 120.0),
            interval_seconds=_env_float("SULLAIRLINK_EXPORT_INTERVAL_SECONDS", 30.0, 5.0, 3600.0),
            batch_size=_env_int("SULLAIRLINK_EXPORT_BATCH_SIZE", 20, 1, MAX_BATCH_EVENTS),
            verify_tls=_env_bool("SULLAIRLINK_EXPORT_VERIFY_TLS", True),
        )

    @classmethod
    def from_persisted(cls, settings: dict[str, Any], secrets: dict[str, str]) -> "DeliveryConfig":
        """Build a config from dashboard settings and the local secret file."""

        def value(name: str, default: Any) -> Any:
            return settings[name] if name in settings else default

        auth_mode = str(value("auth_mode", "none")).strip().lower()
        return cls(
            enabled=str(value("enabled", "false")).strip().lower() in {"1", "true", "yes", "on"},
            url=str(value("url", "")).strip(),
            http_method=str(value("http_method", "POST")).strip().upper(),
            auth_mode=auth_mode,
            bearer_token=str(secrets.get("bearer_token", "")),
            api_key_header=str(value("api_key_header", "X-API-Key")).strip() or "X-API-Key",
            api_key=str(secrets.get("api_key", "")),
            timeout_seconds=max(1.0, min(120.0, float(value("timeout_seconds", 10.0)))),
            interval_seconds=max(5.0, min(3600.0, float(value("interval_seconds", 30.0)))),
            batch_size=max(1, min(MAX_BATCH_EVENTS, int(value("batch_size", 20)))),
            verify_tls=str(value("verify_tls", "true")).strip().lower() in {"1", "true", "yes", "on"},
        )

    def persisted(self) -> dict[str, Any]:
        """Return only non-secret settings suitable for SQLite."""

        return {
            "enabled": str(self.enabled).lower(),
            "url": self.url,
            "http_method": self.http_method,
            "auth_mode": self.auth_mode,
            "api_key_header": self.api_key_header,
            "timeout_seconds": self.timeout_seconds,
            "interval_seconds": self.interval_seconds,
            "batch_size": self.batch_size,
            "verify_tls": str(self.verify_tls).lower(),
        }

    def configuration_error(self) -> str | None:
        if self.http_method not in HTTP_METHODS:
            return f"Unsupported HTTP method: {self.http_method}"
        if self.auth_mode not in AUTH_MODES:
            return f"Unsupported authentication mode: {self.auth_mode}"
        if not self.enabled:
            return None
        if not self.url:
            return "Export is enabled but SULLAIRLINK_EXPORT_URL is empty"
        try:
            parts = urlsplit(self.url)
            hostname = parts.hostname
            # Credentials belong in the configured auth header, not in a URL
            # that may appear in diagnostics, logs, or browser-visible status.
            _ = parts.port  # Validate the port even though delivery does not use it here.
        except ValueError:
            return "Export URL is malformed"
        if parts.scheme not in {"http", "https"} or not hostname:
            return "Export URL must be an absolute http:// or https:// URL"
        if parts.username is not None or parts.password is not None:
            return "Export URL must not include credentials; use an authentication header"
        if any(ord(character) < 32 for character in self.url):
            return "Export URL must not contain control characters"
        if self.auth_mode == "bearer" and not self.bearer_token:
            return "Bearer authentication is selected but its token is empty"
        if self.auth_mode == "api_key" and not self.api_key:
            return "API-key authentication is selected but its key is empty"
        return None

    def public(self) -> dict[str, Any]:
        """Return safe configuration metadata for the dashboard."""

        safe_url = ""
        try:
            parts = urlsplit(self.url)
            hostname = parts.hostname
            port = parts.port
        except ValueError:
            parts = urlsplit("")
            hostname = None
            port = None
        if parts.scheme and hostname:
            display_host = f"[{hostname}]" if ":" in hostname else hostname
            authority = f"{display_host}:{port}" if port is not None else display_host
            safe_url = f"{parts.scheme}://{authority}{parts.path}"
        return {
            "enabled": self.enabled,
            "url": safe_url,
            "http_method": self.http_method if self.http_method in HTTP_METHODS else "invalid",
            "auth_mode": self.auth_mode if self.auth_mode in AUTH_MODES else "invalid",
            "credentials_configured": bool(
                self.auth_mode == "none"
                or (self.auth_mode == "bearer" and self.bearer_token)
                or (self.auth_mode == "api_key" and self.api_key)
            ),
            "api_key_header": self.api_key_header if self.auth_mode == "api_key" else None,
            "timeout_seconds": self.timeout_seconds,
            "interval_seconds": self.interval_seconds,
            "batch_size": self.batch_size,
            "verify_tls": self.verify_tls,
            "payload_schema": PAYLOAD_SCHEMA,
            "configuration_source": "local settings",
        }


class DeliveryWorker:
    """Queue completed polls locally and deliver them asynchronously."""

    def __init__(self, database: SullairDatabase, *, config: DeliveryConfig | None = None):
        self.database = database
        self.config = config or DeliveryConfig.from_env()
        self._secret_path = self.database.path.parent / "delivery-secrets.json"
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._last_success_at_utc: str | None = None
        self._last_error: str | None = None
        self._backlog_alert_active = False
        self._last_queue_depth = 0

    def load_persisted(self) -> None:
        """Load dashboard-saved settings after database initialization."""

        settings = self.database.delivery_settings()
        if settings:
            self.config = DeliveryConfig.from_persisted(settings, self._read_secrets())

    def configure(self, settings: dict[str, Any], secrets: dict[str, str]) -> dict[str, Any]:
        """Persist dashboard settings and apply them to the running worker."""

        config = DeliveryConfig.from_persisted(settings, secrets)
        configuration_error = config.configuration_error()
        if configuration_error is not None:
            raise ValueError(configuration_error)
        self.database.save_delivery_settings(config.persisted())
        self._write_secrets(secrets)
        with self._lock:
            self.config = config
            self._last_error = None
        return self.status()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="sullairlink-delivery", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def enqueue_poll(
        self,
        *,
        compressor_id: int,
        poll_group: str,
        connection_state: str,
        observations: Iterable[RegisterObservation],
        started_at_utc: str,
        finished_at_utc: str,
        error_text: str | None = None,
        availability_transition: str | None = None,
        availability_reason: str | None = None,
    ) -> str | None:
        """Queue one idempotent, versioned envelope for a completed poll."""

        if not self.config.enabled or not self.config.url:
            return None
        observations = tuple(observations)
        # Empty connected batches are normally omitted, except pause/resume markers.
        if not observations and connection_state == "connected" and availability_transition is None:
            return None
        compressor = self.database.compressor_identity(compressor_id)
        event_seed = f"{compressor_id}:{poll_group}:{finished_at_utc}"
        event_id = str(uuid.uuid5(uuid.NAMESPACE_URL, event_seed))
        payload = {
            "schema": PAYLOAD_SCHEMA,
            "event_id": event_id,
            "compressor_id": compressor_id,
            "compressor": compressor,
            "captured_at_utc": finished_at_utc,
            "poll": {
                "group": poll_group,
                "connection_state": connection_state,
                "started_at_utc": started_at_utc,
                "finished_at_utc": finished_at_utc,
                "error": error_text,
            },
            "measurements": [
                {
                    "register_key": observation.register_key,
                    "captured_at_utc": observation.captured_at_utc or finished_at_utc,
                    "raw_words": list(observation.raw_words),
                    "decoded_numeric": observation.decoded_numeric,
                    "decoded_text": observation.decoded_text,
                    "decoded_json": observation.decoded_json,
                    "unit": observation.unit,
                    "status": observation.status,
                    "error_code": observation.error_code,
                    "error_text": observation.error_text,
                    "response_ms": observation.response_ms,
                }
                for observation in observations
            ],
        }
        # Optional gate metadata distinguishes transition events without changing routine payloads.
        if availability_transition is not None:
            payload["poll"]["availability_transition"] = availability_transition
            payload["poll"]["availability_reason"] = availability_reason
        self.database.enqueue_export(
            event_id=event_id,
            compressor_id=compressor_id,
            payload=payload,
            captured_at_utc=finished_at_utc,
            stored_at_utc=utc_now(),
        )
        return event_id

    def status(self) -> dict[str, Any]:
        summary = self.database.export_summary()
        queued = summary["pending"] + summary["failed"]
        with self._lock:
            if queued >= QUEUE_WARNING_THRESHOLD:
                self._backlog_alert_active = True
            elif queued <= QUEUE_RECOVERY_THRESHOLD:
                self._backlog_alert_active = False
            if not self._backlog_alert_active:
                backlog_state = "normal"
            elif queued < self._last_queue_depth:
                backlog_state = "recovering"
            elif queued == self._last_queue_depth:
                backlog_state = "warning"
            else:
                backlog_state = "growing"
            self._last_queue_depth = queued
        error = self.config.configuration_error()
        with self._lock:
            last_error = self._last_error or error
            last_success = self._last_success_at_utc
        if not self.config.enabled:
            state = "disabled"
        elif error:
            state = "misconfigured"
        elif last_error:
            state = "error"
        else:
            state = "ready"
        return {
            **self.config.public(),
            "state": state,
            "worker_running": bool(self._thread and self._thread.is_alive()),
            "last_success_at_utc": last_success,
            "last_error": last_error,
            "queue": summary,
            "backlog_state": backlog_state,
            "backlog_warning_threshold": QUEUE_WARNING_THRESHOLD,
            "backlog_recovery_threshold": QUEUE_RECOVERY_THRESHOLD,
        }

    def _read_secrets(self) -> dict[str, str]:
        try:
            data = json.loads(self._secret_path.read_text(encoding="utf-8"))
            return {
                "bearer_token": str(data.get("bearer_token", "")),
                "api_key": str(data.get("api_key", "")),
            }
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            return {"bearer_token": "", "api_key": ""}

    def _write_secrets(self, secrets: dict[str, str]) -> None:
        self._secret_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({
            "bearer_token": str(secrets.get("bearer_token", "")),
            "api_key": str(secrets.get("api_key", "")),
        }, separators=(",", ":"))
        file_descriptor = os.open(
            self._secret_path,
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
            0o600,
        )
        try:
            with os.fdopen(file_descriptor, "w", encoding="utf-8") as handle:
                handle.write(payload)
        except Exception:
            try:
                os.close(file_descriptor)
            except OSError:
                pass
            raise
        try:
            os.chmod(self._secret_path, 0o600)
        except OSError:
            pass

    def _run(self) -> None:
        while not self._stop_event.is_set():
            if self.config.enabled and self.config.configuration_error() is None:
                try:
                    self._deliver_batch()
                except Exception as exc:
                    with self._lock:
                        self._last_error = f"{type(exc).__name__}: {exc}"
            self._stop_event.wait(self.config.interval_seconds)

    def _deliver_batch(self) -> None:
        rows = self.database.pending_exports(limit=self.config.batch_size)
        if not rows:
            return
        events = [json.loads(str(row["payload_json"])) for row in rows]

        def encode_batch(batch_events: list[dict[str, Any]]) -> bytes:
            return json.dumps(
                {"schema": "sullairlink.export.v1", "events": batch_events},
                separators=(",", ":"),
            ).encode("utf-8")

        body = encode_batch(events)
        while len(body) > MAX_BATCH_BYTES and len(rows) > 1:
            rows.pop()
            events.pop()
            body = encode_batch(events)
        if len(body) > MAX_BATCH_BYTES:
            self._mark_failed(rows, f"Telemetry event exceeds {MAX_BATCH_BYTES}-byte request limit")
            return
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "SullairLink/0.1",
            "X-SullairLink-Payload-Version": PAYLOAD_SCHEMA,
        }
        if self.config.auth_mode == "bearer":
            headers["Authorization"] = f"Bearer {self.config.bearer_token}"
        elif self.config.auth_mode == "api_key":
            headers[self.config.api_key_header] = self.config.api_key
        request = Request(self.config.url, data=body, headers=headers, method=self.config.http_method)
        context = ssl.create_default_context() if self.config.verify_tls else ssl._create_unverified_context()
        attempted_at = utc_now()
        try:
            with urlopen(request, timeout=self.config.timeout_seconds, context=context) as response:
                if not 200 <= int(response.status) < 300:
                    raise RuntimeError(f"HTTP {response.status}")
                response_body = response.read(4096)
            remote_record_id = None
            if response_body:
                try:
                    decoded = json.loads(response_body.decode("utf-8"))
                    if isinstance(decoded, dict) and decoded.get("id") is not None:
                        remote_record_id = str(decoded["id"])
                except (UnicodeDecodeError, json.JSONDecodeError):
                    pass
            for row in rows:
                self.database.update_export_delivery(
                    event_id=str(row["event_id"]),
                    status="acknowledged",
                    sent_at_utc=attempted_at,
                    acknowledged_at_utc=utc_now(),
                    remote_record_id=remote_record_id,
                )
            with self._lock:
                self._last_success_at_utc = attempted_at
                self._last_error = None
        except HTTPError as exc:
            exc.close()
            self._mark_failed(rows, f"HTTP {exc.code}")
        except (OSError, URLError, TimeoutError, RuntimeError) as exc:
            self._mark_failed(rows, f"{type(exc).__name__}: {exc}")

    def _mark_failed(self, rows: list[dict[str, Any]], error: str) -> None:
        for row in rows:
            retry_seconds = min(
                MAX_RETRY_SECONDS,
                self.config.interval_seconds * (2 ** min(int(row.get("attempt_count", 0)), 10)),
            )
            next_attempt = (
                datetime.now(timezone.utc) + timedelta(seconds=retry_seconds)
            ).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            self.database.update_export_delivery(
                event_id=str(row["event_id"]),
                status="failed",
                sent_at_utc=utc_now(),
                error=error,
                next_attempt_at_utc=next_attempt,
            )
        with self._lock:
            self._last_error = error


__all__ = ["AUTH_MODES", "DeliveryConfig", "DeliveryWorker", "HTTP_METHODS", "PAYLOAD_SCHEMA"]
