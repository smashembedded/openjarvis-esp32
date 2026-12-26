"""Synchronous, thread-safe Zenoh bridge for the Issue #2 protocol."""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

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
from openjarvis_esp32_host.protocol_log import ProtocolErrorLog

_LOGGER = logging.getLogger(__name__)

_DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_LIVELINESS_KEY_RE = re.compile(r"^openjarvis/devices/([^/]+)/liveliness$")
_STATUS_KEY_RE = re.compile(r"^openjarvis/devices/([^/]+)/status$")
_STATUS_KEY = "openjarvis/devices/*/status"
_LIVELINESS_KEY = "openjarvis/devices/*/liveliness"
_REQUEST_KEY = "openjarvis/devices/{device_id}/commands/request"
_RESPONSE_KEY = "openjarvis/devices/{device_id}/commands/response"
_TEMPERATURE_KEY = "openjarvis/devices/{device_id}/telemetry/temperature"
_MAX_MESSAGE_BYTES = 512
_MAX_U32 = 0xFFFFFFFF
_MAX_U64 = 0xFFFFFFFFFFFFFFFF
_REJECTED_CODES = {
    "ID_CONFLICT",
    "INVALID_ARGUMENT",
    "SESSION_LIMIT",
    "STALE_COMMAND",
    "STALE_SESSION",
    "UNKNOWN_COMMAND",
    "UNSUPPORTED_OPERATION",
    "UNSUPPORTED_SCHEMA",
}
_PROCESS_SESSION_ID = str(uuid.uuid4())
_PROCESS_STATE_LOCK = threading.RLock()
_PROCESS_SEQUENCES: dict[str, int] = {}
_PROCESS_PENDING: dict[str, _PendingRequest] = {}
_PROCESS_BOOT_IDS: dict[str, str] = {}


@dataclass(slots=True)
class _PendingRequest:
    device_id: str
    request_id: str
    session_id: str
    sequence: int
    event: threading.Event
    result: CommandResult | None = None
    error: ZenohClientError | None = None


class _ProtocolError(ValueError):
    """A received message violates the contract. The text never quotes the message."""


class TemperatureSubscription:
    """Handle returned by :meth:`ZenohClient.subscribe_temperature`."""

    def __init__(
        self,
        client: ZenohClient,
        device_id: str,
        callback: Callable[[TemperatureReading], None],
    ) -> None:
        self.device_id = device_id
        self._client = client
        self._callback = callback
        self._entity: Any | None = None
        self._active = True

    def __enter__(self) -> TemperatureSubscription:
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def close(self) -> None:
        """Stop delivering readings. Closing more than once has no effect."""
        self._client._close_temperature_subscription(self)


class ZenohClient:
    """Synchronous command client with callback-driven device state.

    Multiple devices may have commands in flight at once. The Issue #2
    contract allows at most one in-flight request per device, which this class
    enforces. Zenoh callbacks only validate/update state and signal waiters.
    """

    def __init__(
        self,
        config: ZenohClientConfig | None = None,
        *,
        zenoh_module: Any | None = None,
    ) -> None:
        self.config = config or ZenohClientConfig()
        self._zenoh = zenoh_module
        if self._zenoh is None:
            try:
                import zenoh as zenoh_module_import
            except ImportError as exc:
                raise ZenohConnectionError(
                    "Install the pinned eclipse-zenoh runtime dependency"
                ) from exc
            self._zenoh = zenoh_module_import

        self.session_id = _PROCESS_SESSION_ID
        self._lock = threading.RLock()
        self._closed = False
        self._available: set[str] = set()
        self._statuses: dict[str, DeviceStatus] = {}
        self._pending_by_device: dict[str, _PendingRequest] = {}
        self._response_subscribers: dict[str, Any] = {}
        self._request_publishers: dict[str, Any] = {}
        self._temperature_subscriptions: list[TemperatureSubscription] = []
        self._protocol_errors = ProtocolErrorLog(_LOGGER)
        self._liveliness_subscriber: Any | None = None
        self._status_subscriber: Any | None = None

        try:
            self.session = self._zenoh.open(self._make_zenoh_config())
        except Exception as exc:
            raise ZenohConnectionError(f"Could not open Zenoh session: {exc}") from exc

        try:
            liveliness = self.session.liveliness()
            self._liveliness_subscriber = liveliness.declare_subscriber(
                _LIVELINESS_KEY,
                self._on_liveliness,
                history=True,
            )
            self._status_subscriber = self.session.declare_subscriber(
                _STATUS_KEY,
                self._on_status,
            )
        except Exception as exc:
            self.close()
            raise ZenohConnectionError(
                f"Could not declare Zenoh discovery subscribers: {exc}"
            ) from exc

    def _make_zenoh_config(self) -> Any:
        config = self._zenoh.Config()
        config.insert_json5("mode", json.dumps(self.config.mode))
        if self.config.connect_endpoints:
            config.insert_json5(
                "connect/endpoints", json.dumps(list(self.config.connect_endpoints))
            )
        return config

    def __enter__(self) -> ZenohClient:
        with self._lock:
            self._ensure_open_locked()
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def close(self) -> None:
        """Close Zenoh entities and explicitly fail any pending commands."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            pending = list(self._pending_by_device.values())
            for item in pending:
                self._resolve_locked(
                    item,
                    error=CommunicationError(
                        "Zenoh client closed while request pending"
                    ),
                )
            self._available.clear()
            for device_id, status in tuple(self._statuses.items()):
                self._statuses[device_id] = replace(status, available=False)
            entities = [
                self._liveliness_subscriber,
                self._status_subscriber,
                *self._response_subscribers.values(),
                *self._request_publishers.values(),
                *(item._entity for item in self._temperature_subscriptions),
            ]
            for subscription in self._temperature_subscriptions:
                subscription._active = False
            self._temperature_subscriptions.clear()
            self._liveliness_subscriber = None
            self._status_subscriber = None
            self._response_subscribers.clear()
            self._request_publishers.clear()
            session = getattr(self, "session", None)

        for entity in entities:
            if entity is not None:
                try:
                    entity.undeclare()
                except Exception:
                    pass
        if session is not None:
            try:
                session.close()
            except Exception:
                pass

    def get_available_devices(self) -> tuple[str, ...]:
        """Return device IDs whose Liveliness token is currently present."""
        with self._lock:
            self._ensure_open_locked()
            return tuple(sorted(self._available))

    def get_device_status(self, device_id: str) -> DeviceStatus | None:
        """Return the latest status, or None before any valid status arrives."""
        self._validate_device_id(device_id)
        with self._lock:
            self._ensure_open_locked()
            status = self._statuses.get(device_id)
            if status is None:
                return None
            return replace(status, available=device_id in self._available)

    def subscribe_temperature(
        self,
        device_id: str,
        callback: Callable[[TemperatureReading], None],
    ) -> TemperatureSubscription:
        """Deliver each valid temperature telemetry message of one device.

        The callback runs on a Zenoh thread, so it must return quickly and must not
        call ``send_command``. Its exceptions are logged and do not stop delivery.
        Readings are not stored. The device does not have to be available yet.
        """
        self._validate_device_id(device_id)
        if not callable(callback):
            raise TypeError("callback must be callable")
        subscription = TemperatureSubscription(self, device_id, callback)
        with self._lock:
            self._ensure_open_locked()
            try:
                subscription._entity = self.session.declare_subscriber(
                    _TEMPERATURE_KEY.format(device_id=device_id),
                    lambda sample: self._on_temperature(subscription, sample),
                )
            except Exception as exc:
                raise CommunicationError(
                    f"Could not subscribe to temperature telemetry: {exc}"
                ) from exc
            self._temperature_subscriptions.append(subscription)
        return subscription

    def _close_temperature_subscription(
        self, subscription: TemperatureSubscription
    ) -> None:
        with self._lock:
            if not subscription._active:
                return
            subscription._active = False
            self._temperature_subscriptions.remove(subscription)
        # Not under the lock: a running callback may be waiting for it.
        try:
            subscription._entity.undeclare()
        except Exception as exc:
            raise CommunicationError(
                f"Could not close the temperature subscription: {exc}"
            ) from exc

    def send_command(
        self,
        device_id: str,
        operation: str,
        payload: dict[str, Any],
        *,
        timeout: float = 3.0,
    ) -> CommandResult:
        """Publish one generic command and wait for its correlated response.

        ``timeout`` includes the time spent publishing. Zenoh cannot interrupt a
        publication that is blocked by congestion, so the call can return late.
        """
        self._validate_device_id(device_id)
        if not isinstance(operation, str) or not operation:
            raise InvalidRequestError("operation must be a non-empty string")
        if not isinstance(payload, dict):
            raise InvalidRequestError("payload must be an object")
        if "operation" in payload:
            raise InvalidRequestError("payload must not override operation")
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or timeout <= 0
        ):
            raise InvalidRequestError("timeout must be a positive number")
        if not math.isfinite(float(timeout)):
            raise InvalidRequestError("timeout must be finite")
        if not self._is_json_value(payload):
            raise InvalidRequestError("payload must contain only JSON values")

        pending = _PendingRequest(
            device_id=device_id,
            request_id=str(uuid.uuid4()),
            session_id=self.session_id,
            sequence=0,
            event=threading.Event(),
        )
        try:
            publisher, encoded = self._prepare_request(pending, operation, payload)
            deadline = time.monotonic() + float(timeout)
            try:
                publisher.put(encoded)
            except Exception as exc:
                error = CommunicationError(f"Could not publish command: {exc}")
                error.__cause__ = exc
                with self._lock:
                    self._resolve_locked(pending, error=error)

            # With no time left, this still accepts an outcome that is already known.
            if not pending.event.wait(max(0.0, deadline - time.monotonic())):
                with self._lock:
                    self._resolve_locked(
                        pending,
                        error=RequestTimeoutError(
                            f"No matching response for request {pending.request_id} "
                            f"within {timeout} seconds"
                        ),
                    )
        except BaseException:
            # Also covers KeyboardInterrupt: the device must not stay marked busy. This
            # has no effect if the request is already resolved, e.g. by close().
            with self._lock:
                self._resolve_locked(
                    pending, error=CommunicationError("Command was abandoned")
                )
            raise
        if pending.error is not None:
            raise pending.error
        if pending.result is None:
            raise CommunicationError("Pending request completed without a result")
        return pending.result

    def _prepare_request(
        self, pending: _PendingRequest, operation: str, payload: dict[str, Any]
    ) -> tuple[Any, bytes]:
        """Register the request, then return its publisher and encoded envelope."""
        device_id = pending.device_id
        with self._lock:
            self._ensure_open_locked()
            if device_id not in self._available:
                raise DeviceUnavailableError(f"Device {device_id!r} is unavailable")
            with _PROCESS_STATE_LOCK:
                if device_id in _PROCESS_PENDING:
                    raise RequestInProgressError(
                        f"A command is already pending for device {device_id!r}"
                    )
                sequence = _PROCESS_SEQUENCES.get(device_id, 0) + 1
                if sequence > _MAX_U32:
                    raise InvalidRequestError("per-device sequence number is exhausted")
                pending.sequence = sequence
                _PROCESS_PENDING[device_id] = pending
                _PROCESS_SEQUENCES[device_id] = sequence
            self._pending_by_device[device_id] = pending

            request = {
                "schema_version": 1,
                "id": pending.request_id,
                "type": "command.request",
                "device_id": device_id,
                "session_id": pending.session_id,
                "sequence": sequence,
                "payload": {"operation": operation, **payload},
            }
            try:
                encoded = json.dumps(
                    request,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    allow_nan=False,
                ).encode("utf-8")
            except (TypeError, ValueError) as exc:
                raise InvalidRequestError(
                    f"payload is not JSON serializable: {exc}"
                ) from exc
            if len(encoded) > _MAX_MESSAGE_BYTES:
                raise InvalidRequestError(
                    f"request is {len(encoded)} bytes; maximum is {_MAX_MESSAGE_BYTES}"
                )

            try:
                # The response subscription must exist before the request is published.
                if device_id not in self._response_subscribers:
                    self._response_subscribers[device_id] = (
                        self.session.declare_subscriber(
                            _RESPONSE_KEY.format(device_id=device_id),
                            lambda sample: self._on_response(device_id, sample),
                        )
                    )
                if device_id not in self._request_publishers:
                    self._request_publishers[device_id] = (
                        self.session.declare_publisher(
                            _REQUEST_KEY.format(device_id=device_id),
                            reliability=self._zenoh.Reliability.RELIABLE,
                            # The default, DROP, can silently discard even
                            # Reliable messages when the link is congested.
                            congestion_control=self._zenoh.CongestionControl.BLOCK,
                        )
                    )
            except Exception as exc:
                raise CommunicationError(
                    f"Could not prepare command entities: {exc}"
                ) from exc
            return self._request_publishers[device_id], encoded

    def _on_liveliness(self, sample: Any) -> None:
        try:
            key = str(sample.key_expr)
            match = _LIVELINESS_KEY_RE.fullmatch(key)
            if match is None:
                return
            device_id = match.group(1)
            if not _DEVICE_ID_RE.fullmatch(device_id):
                self._protocol_errors.record(
                    None, "liveliness", "invalid device ID in key"
                )
                return
            if sample.kind == self._zenoh.SampleKind.PUT:
                with self._lock:
                    if not self._closed:
                        self._available.add(device_id)
            elif sample.kind == self._zenoh.SampleKind.DELETE:
                with self._lock:
                    if self._closed:
                        return
                    self._available.discard(device_id)
                    status = self._statuses.get(device_id)
                    if status is not None:
                        self._statuses[device_id] = replace(status, available=False)
                    pending = self._pending_by_device.get(device_id)
                    if pending is not None:
                        self._resolve_locked(
                            pending,
                            error=DeviceUnavailableError(
                                f"Device {device_id!r} became unavailable"
                            ),
                        )
        except Exception:
            # A callback must never propagate malformed network data to Zenoh.
            return

    def _on_status(self, sample: Any) -> None:
        key_match = _STATUS_KEY_RE.fullmatch(str(sample.key_expr))
        if key_match is None:
            return
        device_id: str | None = key_match.group(1)
        try:
            if not _DEVICE_ID_RE.fullmatch(device_id):
                device_id = None
                raise _ProtocolError("invalid device ID in key")
            status = self._parse_status(self._decode_message(sample), device_id)
        except _ProtocolError as exc:
            self._protocol_errors.record(device_id, "device.status", str(exc))
            return

        with self._lock:
            if self._closed:
                return
            self._observe_boot_locked(status.device_id, status.boot_id)
            available = status.device_id in self._available
            self._statuses[status.device_id] = replace(status, available=available)

    def _on_temperature(
        self, subscription: TemperatureSubscription, sample: Any
    ) -> None:
        device_id = subscription.device_id
        try:
            reading = self._parse_temperature(self._decode_message(sample), device_id)
        except _ProtocolError as exc:
            self._protocol_errors.record(device_id, "temperature.telemetry", str(exc))
            return

        with self._lock:
            if self._closed or not subscription._active:
                return
            self._observe_boot_locked(device_id, reading.boot_id)
        try:
            subscription._callback(reading)
        except Exception:
            _LOGGER.exception(
                "Temperature callback failed for device %s",
                device_id,
                extra={"device_id": device_id},
            )

    def _observe_boot_locked(self, device_id: str, boot_id: str) -> None:
        """Fail a pending request if the device has rebooted since it was last seen."""
        prior_boot = self._boot_id_for(device_id)
        self._set_boot_id(device_id, boot_id)
        pending = self._pending_by_device.get(device_id)
        if prior_boot in (None, boot_id) or pending is None:
            return
        self._resolve_locked(
            pending,
            error=ExecutionOutcomeUnknownError(
                f"Device {device_id!r} rebooted while request "
                f"{pending.request_id} was pending"
            ),
        )

    def _on_response(self, device_id: str, sample: Any) -> None:
        try:
            message = self._decode_message(sample)
            response = self._parse_response(message, device_id)
        except _ProtocolError as exc:
            # A pending request keeps waiting for a valid response or its timeout.
            self._protocol_errors.record(device_id, "command.response", str(exc))
            return

        with self._lock:
            if self._closed:
                return
            pending = self._pending_by_device.get(device_id)
            mismatched = self._mismatched_fields(pending, response)
            if pending is not None and not mismatched:
                previous = self._statuses.get(device_id)
                if previous is not None:
                    self._statuses[device_id] = replace(
                        previous,
                        boot_id=response.boot_id,
                        timestamp_ms=response.timestamp_ms,
                    )
                self._set_boot_id(device_id, response.boot_id)
                error = self._command_error(message.get("error"))
                self._resolve_locked(
                    pending, result=None if error else response, error=error
                )
                return

        if pending is not None and (
            "id" not in mismatched
            or ("session_id" not in mismatched and "sequence" not in mismatched)
        ):
            self._protocol_errors.record(
                device_id,
                "command.response",
                f"response does not match the pending request: {', '.join(mismatched)}",
            )
        else:
            # Normal for a late or repeated response, or for another host's request.
            _LOGGER.debug("Ignored unrelated response from device %s", device_id)

    @staticmethod
    def _mismatched_fields(
        pending: _PendingRequest | None, response: CommandResult
    ) -> list[str]:
        """List the differing fields. Parsing has already checked device_id."""
        if pending is None:
            return []
        fields = (
            ("id", pending.request_id, response.request_id),
            ("session_id", pending.session_id, response.session_id),
            ("sequence", pending.sequence, response.sequence),
        )
        return [name for name, expected, actual in fields if expected != actual]

    @staticmethod
    def _decode_message(sample: Any) -> dict[str, Any]:
        raw = sample.payload.to_bytes()
        if len(raw) > _MAX_MESSAGE_BYTES:
            raise _ProtocolError("message exceeds 512 bytes")

        def reject_constant(_value: str) -> None:
            raise ValueError("NaN and Infinity are not JSON")

        try:
            message = json.loads(raw.decode("utf-8"), parse_constant=reject_constant)
        except ValueError as exc:
            raise _ProtocolError("malformed JSON") from exc
        if not isinstance(message, dict):
            raise _ProtocolError("message is not a JSON object")
        return message

    @classmethod
    def _parse_envelope(
        cls, message: dict[str, Any], message_type: str, device_id: str
    ) -> tuple[str, str, int]:
        """Validate the fields common to all device messages."""
        schema_version = message.get("schema_version")
        if type(schema_version) is not int:
            raise _ProtocolError("invalid schema_version")
        if schema_version != 1:
            raise _ProtocolError("unsupported schema_version")
        if message.get("type") != message_type:
            raise _ProtocolError("unexpected type")
        if message.get("device_id") != device_id:
            raise _ProtocolError("device_id does not match the key")
        message_id = message.get("id")
        if not isinstance(message_id, str) or not message_id:
            raise _ProtocolError("invalid id")
        boot_id = cls._uuid4_field(message.get("boot_id"), "boot_id")
        timestamp = cls._unsigned(message.get("timestamp_ms"), _MAX_U64, "timestamp_ms")
        return message_id, boot_id, timestamp

    @classmethod
    def _parse_status(cls, message: dict[str, Any], device_id: str) -> DeviceStatus:
        _, boot_id, timestamp = cls._parse_envelope(message, "device.status", device_id)
        payload = message.get("payload")
        if not isinstance(payload, dict):
            raise _ProtocolError("invalid payload")
        firmware = payload.get("firmware_version")
        wifi_connected = payload.get("wifi_connected")
        temperature_sensor = payload.get("temperature_sensor")
        if not isinstance(firmware, str) or not firmware:
            raise _ProtocolError("invalid firmware_version")
        if not isinstance(wifi_connected, bool):
            raise _ProtocolError("invalid wifi_connected")
        if temperature_sensor not in ("ready", "unavailable", "error"):
            raise _ProtocolError("invalid temperature_sensor")
        return DeviceStatus(
            device_id=device_id,
            boot_id=boot_id,
            firmware_version=firmware,
            wifi_connected=wifi_connected,
            temperature_sensor=temperature_sensor,
            timestamp_ms=timestamp,
            available=False,
        )

    @classmethod
    def _parse_temperature(
        cls, message: dict[str, Any], device_id: str
    ) -> TemperatureReading:
        message_id, boot_id, timestamp = cls._parse_envelope(
            message, "temperature.telemetry", device_id
        )
        payload = message.get("payload")
        if not isinstance(payload, dict):
            raise _ProtocolError("invalid payload")
        value = payload.get("temperature_c")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise _ProtocolError("invalid temperature_c")
        try:
            temperature = float(value)
        except OverflowError as exc:
            raise _ProtocolError("invalid temperature_c") from exc
        if not math.isfinite(temperature):
            raise _ProtocolError("invalid temperature_c")
        return TemperatureReading(
            message_id=message_id,
            device_id=device_id,
            boot_id=boot_id,
            timestamp_ms=timestamp,
            temperature_c=temperature,
        )

    @classmethod
    def _parse_response(cls, message: dict[str, Any], device_id: str) -> CommandResult:
        request_id, boot_id, timestamp = cls._parse_envelope(
            message, "command.response", device_id
        )
        session_id = message.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            raise _ProtocolError("invalid session_id")
        sequence = cls._unsigned(message.get("sequence"), _MAX_U32, "sequence")
        if ("payload" in message) == ("error" in message):
            raise _ProtocolError("response must contain either payload or error")
        if "error" in message:
            error = message["error"]
            if (
                not isinstance(error, dict)
                or not isinstance(error.get("code"), str)
                or not error["code"]
                or not isinstance(error.get("message"), str)
            ):
                raise _ProtocolError("invalid error")
        elif not isinstance(message["payload"], dict):
            raise _ProtocolError("invalid payload")
        return CommandResult(
            request_id=request_id,
            device_id=device_id,
            session_id=session_id,
            sequence=sequence,
            boot_id=boot_id,
            timestamp_ms=timestamp,
            payload=message.get("payload", {}),
        )

    @staticmethod
    def _command_error(error: Any) -> ZenohClientError | None:
        if error is None:
            return None
        code = error["code"]
        message = error["message"]
        if code in _REJECTED_CODES:
            return CommandRejectedError(code, message)
        return CommandExecutionFailedError(code, message)

    @staticmethod
    def _is_json_value(value: Any) -> bool:
        if value is None or isinstance(value, (str, bool, int)):
            return True
        if isinstance(value, float):
            return math.isfinite(value)
        if isinstance(value, list):
            return all(ZenohClient._is_json_value(item) for item in value)
        if isinstance(value, dict):
            return all(
                isinstance(key, str) and ZenohClient._is_json_value(item)
                for key, item in value.items()
            )
        return False

    @staticmethod
    def _unsigned(value: Any, maximum: int, name: str) -> int:
        if type(value) is not int or not 0 <= value <= maximum:
            raise _ProtocolError(f"invalid {name}")
        return value

    @staticmethod
    def _uuid4_field(value: Any, name: str) -> str:
        try:
            if isinstance(value, str) and uuid.UUID(value).version == 4:
                return value
        except ValueError:
            pass
        raise _ProtocolError(f"invalid {name}")

    @staticmethod
    def _validate_device_id(device_id: str) -> None:
        if not isinstance(device_id, str) or not _DEVICE_ID_RE.fullmatch(device_id):
            raise InvalidRequestError(
                "device_id may contain only letters, digits, '_' and '-'"
            )

    def _ensure_open_locked(self) -> None:
        if self._closed:
            raise CommunicationError("Zenoh client is closed")

    def _resolve_locked(
        self,
        pending: _PendingRequest,
        *,
        result: CommandResult | None = None,
        error: ZenohClientError | None = None,
    ) -> None:
        """Set the outcome once and release the device; later calls have no effect."""
        if pending.event.is_set():
            return
        pending.result = result
        pending.error = error
        if self._pending_by_device.get(pending.device_id) is pending:
            del self._pending_by_device[pending.device_id]
        with _PROCESS_STATE_LOCK:
            if _PROCESS_PENDING.get(pending.device_id) is pending:
                del _PROCESS_PENDING[pending.device_id]
        pending.event.set()

    @staticmethod
    def _boot_id_for(device_id: str) -> str | None:
        with _PROCESS_STATE_LOCK:
            return _PROCESS_BOOT_IDS.get(device_id)

    @staticmethod
    def _set_boot_id(device_id: str, boot_id: str) -> None:
        with _PROCESS_STATE_LOCK:
            _PROCESS_BOOT_IDS[device_id] = boot_id
