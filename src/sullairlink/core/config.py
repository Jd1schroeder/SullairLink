"""Runtime configuration for the local SullairLink application."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppConfig:
    compressor_ip: str = "169.254.1.3"
    modbus_port: int = 502
    device_id: int = 1
    web_host: str = "127.0.0.1"
    web_port: int = 8765
    poll_seconds: int = 30
    database_path: Path = Path("data") / "sullairlink.sqlite3"

