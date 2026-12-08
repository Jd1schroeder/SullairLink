"""Runtime configuration for the local SullairLink application."""

from collections.abc import Mapping
from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class AppConfig:
    compressor_ip: str = "169.254.1.3"
    modbus_port: int = 502
    device_id: int = 1
    compressor_name: str = "Sullair SN5509V"
    compressor_model: str = "SN5509V 75 AC"
    compressor_serial_number: str = "202202090013"
    web_host: str = "127.0.0.1"
    web_port: int = 8765
    poll_seconds: int = 30
    database_path: Path = Path("data") / "sullairlink.sqlite3"

    @classmethod
    def from_environment(cls, environ: Mapping[str, str] | None = None) -> "AppConfig":
        """Build application settings from the established environment variables."""
        values = os.environ if environ is None else environ

        def integer(name: str, default: int) -> int:
            value = values.get(name)
            return default if value is None else int(value)

        return cls(
            compressor_ip=values.get("SULLAIRLINK_COMPRESSOR_IP", "169.254.1.3"),
            modbus_port=integer("SULLAIRLINK_MODBUS_PORT", 502),
            device_id=integer("SULLAIRLINK_DEVICE_ID", 1),
            compressor_name=values.get("SULLAIRLINK_COMPRESSOR_NAME", "Sullair SN5509V"),
            compressor_model=values.get("SULLAIRLINK_COMPRESSOR_MODEL", "SN5509V 75 AC"),
            compressor_serial_number=values.get("SULLAIRLINK_COMPRESSOR_SERIAL_NUMBER", "202202090013"),
            web_host=values.get("SULLAIRLINK_WEB_HOST", "127.0.0.1"),
            web_port=integer("SULLAIRLINK_WEB_PORT", 8765),
            poll_seconds=integer("SULLAIRLINK_POLL_SECONDS", 30),
            database_path=Path(values.get("SULLAIRLINK_DATABASE", "data/sullairlink.sqlite3")),
        )
