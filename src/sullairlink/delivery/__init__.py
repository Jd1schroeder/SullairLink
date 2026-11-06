"""Optional, read-only telemetry delivery to a remote HTTP API."""

from .exporter import DeliveryConfig, DeliveryWorker

__all__ = ["DeliveryConfig", "DeliveryWorker"]
