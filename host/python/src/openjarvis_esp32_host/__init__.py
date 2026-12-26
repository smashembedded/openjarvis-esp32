"""Python host package for the OpenJarvis ESP32 project."""

__version__ = "0.1.0"

from openjarvis_esp32_host.exceptions import (
    CommandExecutionFailedError,
    CommandRejectedError,
    CommunicationError,
    DeviceUnavailableError,
    ExecutionOutcomeUnknownError,
    InvalidRequestError,
    RequestInProgressError,
    RequestTimeoutError,
    ZenohClientError,
    ZenohConnectionError,
)
from openjarvis_esp32_host.models import (
    CommandResult,
    DeviceStatus,
    TemperatureReading,
    ZenohClientConfig,
)
from openjarvis_esp32_host.zenoh_client import TemperatureSubscription, ZenohClient

__all__ = [
    "CommandExecutionFailedError",
    "CommandRejectedError",
    "CommandResult",
    "CommunicationError",
    "DeviceStatus",
    "DeviceUnavailableError",
    "ExecutionOutcomeUnknownError",
    "InvalidRequestError",
    "RequestInProgressError",
    "RequestTimeoutError",
    "TemperatureReading",
    "TemperatureSubscription",
    "ZenohClient",
    "ZenohClientConfig",
    "ZenohClientError",
    "ZenohConnectionError",
]
