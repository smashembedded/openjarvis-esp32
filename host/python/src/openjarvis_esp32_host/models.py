"""Protocol data structures shared by the Python Host bridge."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ZenohClientConfig:
    """Connection settings for a Zenoh client session."""

    connect_endpoints: tuple[str, ...] = ("tcp/127.0.0.1:7447",)
    mode: str = "client"

    def __post_init__(self) -> None:
        if self.mode not in {"client", "peer", "router"}:
            raise ValueError("mode must be 'client', 'peer', or 'router'")
        if any(
            not isinstance(endpoint, str) or not endpoint
            for endpoint in self.connect_endpoints
        ):
            raise ValueError("connect_endpoints must contain non-empty strings")


@dataclass(frozen=True, slots=True)
class DeviceStatus:
    """Latest validated status message plus current Liveliness state."""

    device_id: str
    boot_id: str
    firmware_version: str
    wifi_connected: bool
    temperature_sensor: str
    timestamp_ms: int
    available: bool


@dataclass(frozen=True, slots=True)
class TemperatureReading:
    """A validated, unsolicited temperature telemetry message."""

    message_id: str
    device_id: str
    boot_id: str
    timestamp_ms: int
    temperature_c: float


@dataclass(frozen=True, slots=True)
class CommandResult:
    """A successful, correlated firmware command response."""

    request_id: str
    device_id: str
    session_id: str
    sequence: int
    boot_id: str
    timestamp_ms: int
    payload: dict[str, Any]
