"""Application-specific exception types."""


class SullairLinkError(Exception):
    """Base exception for expected SullairLink failures."""


class ModbusReadError(SullairLinkError):
    """Raised when a read-only Modbus request cannot be completed."""
