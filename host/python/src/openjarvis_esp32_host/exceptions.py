"""Typed errors raised by the Python Host Zenoh bridge."""


class ZenohClientError(RuntimeError):
    """Base class for bridge failures."""


class ZenohConnectionError(ZenohClientError):
    """The Zenoh session or a required entity could not be initialized."""


class DeviceUnavailableError(ZenohClientError):
    """The device has no currently live Liveliness token."""


class InvalidRequestError(ZenohClientError, ValueError):
    """A command cannot be represented by the communication contract."""


class RequestInProgressError(InvalidRequestError):
    """A command is already pending for this device."""


class RequestTimeoutError(ZenohClientError, TimeoutError):
    """No correlated response arrived before the request deadline."""


class CommunicationError(ZenohClientError):
    """The request could not be published or the client was closed."""


class ExecutionOutcomeUnknownError(ZenohClientError):
    """The ESP32 rebooted while the request outcome was still pending."""


class DeviceCommandError(ZenohClientError):
    """Base class for a valid negative response from the ESP32."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class CommandRejectedError(DeviceCommandError):
    """The device rejected the command without executing it."""


class CommandExecutionFailedError(DeviceCommandError):
    """The device accepted the command but reported an execution failure."""
