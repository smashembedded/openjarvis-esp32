from __future__ import annotations

import json
import logging
import signal
import threading
import time
import uuid
from enum import Enum
from importlib import import_module
from types import SimpleNamespace

import pytest

from openjarvis_esp32_host import (
    CommandRejectedError,
    CommunicationError,
    DeviceUnavailableError,
    ExecutionOutcomeUnknownError,
    InvalidRequestError,
    RequestInProgressError,
    RequestTimeoutError,
    TemperatureReading,
    ZenohClient,
    ZenohClientConfig,
)

_client_module = import_module("openjarvis_esp32_host.zenoh_client")


@pytest.fixture(autouse=True)
def reset_process_protocol_state():
    with _client_module._PROCESS_STATE_LOCK:
        _client_module._PROCESS_SEQUENCES.clear()
        _client_module._PROCESS_PENDING.clear()
        _client_module._PROCESS_BOOT_IDS.clear()


class _SampleKind(Enum):
    PUT = "put"
    DELETE = "delete"


class _Reliability(Enum):
    BEST_EFFORT = "best_effort"
    RELIABLE = "reliable"


class _CongestionControl(Enum):
    BLOCK = "block"
    DROP = "drop"


class _Config:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def insert_json5(self, key: str, value: str) -> None:
        self.values[key] = value


class _Payload:
    def __init__(self, value: bytes) -> None:
        self.value = value

    def to_bytes(self) -> bytes:
        return self.value


class _Sample:
    def __init__(self, key: str, value: bytes, kind: _SampleKind) -> None:
        self.key_expr = key
        self.payload = _Payload(value)
        self.kind = kind


class _Entity:
    def __init__(self) -> None:
        self.undeclared = False

    def undeclare(self) -> None:
        self.undeclared = True


class _Subscriber(_Entity):
    def __init__(self, key: str, handler, history: bool | None = None) -> None:
        super().__init__()
        self.key = key
        self.handler = handler
        self.history = history


class _Publisher(_Entity):
    def __init__(
        self,
        key: str,
        reliability: _Reliability,
        congestion_control: _CongestionControl,
    ) -> None:
        super().__init__()
        self.key = key
        self.reliability = reliability
        self.congestion_control = congestion_control
        self.payloads: list[bytes] = []
        self.published = threading.Event()
        self.fail_publish = False

    def put(self, payload: bytes) -> None:
        if self.fail_publish:
            raise RuntimeError("network unavailable")
        self.payloads.append(payload)
        self.published.set()


class _Liveliness:
    def __init__(self, session: _Session) -> None:
        self.session = session

    def declare_subscriber(self, key: str, handler, *, history: bool = False):
        return self.session.add_subscriber(key, handler, history)


class _Session:
    def __init__(self) -> None:
        self.subscribers: list[_Subscriber] = []
        self.publishers: dict[str, _Publisher] = {}
        self.closed = False

    def liveliness(self) -> _Liveliness:
        return _Liveliness(self)

    def add_subscriber(self, key: str, handler, history: bool | None = None):
        subscriber = _Subscriber(key, handler, history)
        self.subscribers.append(subscriber)
        return subscriber

    def declare_subscriber(self, key: str, handler):
        return self.add_subscriber(key, handler)

    def declare_publisher(
        self,
        key: str,
        *,
        reliability: _Reliability,
        congestion_control: _CongestionControl = _CongestionControl.DROP,
    ):
        publisher = _Publisher(key, reliability, congestion_control)
        self.publishers[key] = publisher
        return publisher

    def emit(self, key: str, message: bytes, kind: _SampleKind = _SampleKind.PUT):
        sample = _Sample(key, message, kind)
        for subscriber in tuple(self.subscribers):
            if not subscriber.undeclared and _key_matches(subscriber.key, key):
                subscriber.handler(sample)

    def close(self) -> None:
        self.closed = True


class _Zenoh:
    Config = _Config
    SampleKind = _SampleKind
    Reliability = _Reliability
    CongestionControl = _CongestionControl

    def __init__(self) -> None:
        self.session = _Session()
        self.config: _Config | None = None

    def open(self, config: _Config) -> _Session:
        self.config = config
        return self.session


def _key_matches(pattern: str, key: str) -> bool:
    expected = pattern.split("/")
    actual = key.split("/")
    return len(expected) == len(actual) and all(
        left == "*" or left == right for left, right in zip(expected, actual)
    )


def _uuid4() -> str:
    return str(uuid.uuid4())


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode()


def _response(request: dict, *, boot_id: str | None = None, payload=None) -> bytes:
    return _json_bytes(
        {
            "schema_version": 1,
            "id": request["id"],
            "type": "command.response",
            "device_id": request["device_id"],
            "session_id": request["session_id"],
            "sequence": request["sequence"],
            "boot_id": boot_id or _uuid4(),
            "timestamp_ms": 1234,
            "payload": payload or {"operation": "test", "state": "applied"},
        }
    )


def _make_client() -> tuple[ZenohClient, _Zenoh]:
    zenoh = _Zenoh()
    client = ZenohClient(
        ZenohClientConfig(connect_endpoints=("tcp/router:7447",)),
        zenoh_module=zenoh,
    )
    return client, zenoh


def _alive(zenoh: _Zenoh, device_id: str, kind=_SampleKind.PUT) -> None:
    zenoh.session.emit(f"openjarvis/devices/{device_id}/liveliness", b"", kind=kind)


def _start_command(client: ZenohClient, device_id: str, timeout: float = 1.0):
    outcome: dict[str, object] = {}
    done = threading.Event()
    key = f"openjarvis/devices/{device_id}/commands/request"
    previous_count = (
        len(client.session.publishers[key].payloads)
        if key in client.session.publishers
        else 0
    )

    def run() -> None:
        try:
            outcome["result"] = client.send_command(
                device_id, "test.run", {"value": 7}, timeout=timeout
            )
        except Exception as exc:  # surfaced to the test thread
            outcome["error"] = exc
        finally:
            done.set()

    thread = threading.Thread(target=run)
    thread.start()
    deadline = time.monotonic() + 1
    while (
        key not in client.session.publishers
        or len(client.session.publishers[key].payloads) <= previous_count
    ) and time.monotonic() < deadline:
        time.sleep(0.001)
    publisher = client.session.publishers[key]
    assert publisher.published.wait(1)
    request = json.loads(publisher.payloads[-1])
    return thread, done, outcome, request


def test_request_envelope_uuid_sequence_size_and_reliable_delivery() -> None:
    client, zenoh = _make_client()
    try:
        assert uuid.UUID(client.session_id).version == 4
        configured = zenoh.config.values
        assert json.loads(configured["mode"]) == "client"
        assert json.loads(configured["connect/endpoints"]) == ["tcp/router:7447"]
        _alive(zenoh, "esp32-01")

        thread, done, outcome, request = _start_command(client, "esp32-01")
        assert uuid.UUID(request["id"]).version == 4
        assert request["session_id"] == client.session_id
        assert request["sequence"] == 1
        assert request["payload"] == {"operation": "test.run", "value": 7}
        assert len(_json_bytes(request)) <= 512
        publisher = zenoh.session.publishers[
            "openjarvis/devices/esp32-01/commands/request"
        ]
        assert publisher.reliability is _Reliability.RELIABLE
        assert publisher.congestion_control is _CongestionControl.BLOCK

        zenoh.session.emit(
            "openjarvis/devices/esp32-01/commands/response", _response(request)
        )
        assert done.wait(1)
        thread.join()
        assert "error" not in outcome
        assert outcome["result"].request_id == request["id"]
        second_thread, second_done, second_outcome, second_request = _start_command(
            client, "esp32-01"
        )
        assert second_request["sequence"] == 2
        assert second_request["session_id"] == request["session_id"]
        assert second_request["id"] != request["id"]
        zenoh.session.emit(
            "openjarvis/devices/esp32-01/commands/response",
            _response(second_request),
        )
        assert second_done.wait(1)
        second_thread.join()
        assert "error" not in second_outcome
    finally:
        client.close()


def test_oversized_and_invalid_requests_are_rejected_without_publish() -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    try:
        with pytest.raises(InvalidRequestError, match="512"):
            client.send_command("esp32-01", "test.run", {"value": "x" * 600})
        with pytest.raises(InvalidRequestError, match="override"):
            client.send_command("esp32-01", "test.run", {"operation": "other"})
        assert not zenoh.session.publishers
    finally:
        client.close()


def test_request_at_exact_512_byte_limit_is_published(monkeypatch) -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    request_id = str(uuid.uuid4())
    monkeypatch.setattr(_client_module.uuid, "uuid4", lambda: uuid.UUID(request_id))
    template = {
        "schema_version": 1,
        "id": request_id,
        "type": "command.request",
        "device_id": "esp32-01",
        "session_id": client.session_id,
        "sequence": 1,
        "payload": {"operation": "test.run", "value": ""},
    }
    padding = 512 - len(_json_bytes(template))
    try:
        outcome: dict[str, object] = {}
        done = threading.Event()

        def run() -> None:
            try:
                outcome["result"] = client.send_command(
                    "esp32-01", "test.run", {"value": "x" * padding}, timeout=1
                )
            except Exception as exc:
                outcome["error"] = exc
            finally:
                done.set()

        worker = threading.Thread(target=run)
        worker.start()
        publisher = zenoh.session.publishers[
            "openjarvis/devices/esp32-01/commands/request"
        ]
        assert publisher.published.wait(1)
        assert len(publisher.payloads[-1]) == 512
        request = json.loads(publisher.payloads[-1])
        zenoh.session.emit(
            "openjarvis/devices/esp32-01/commands/response",
            _response(request),
        )
        assert done.wait(1)
        worker.join()
        assert "error" not in outcome
    finally:
        client.close()


def test_device_liveliness_and_validated_status_tracking() -> None:
    client, zenoh = _make_client()
    try:
        subscriber = next(
            sub
            for sub in zenoh.session.subscribers
            if sub.key == "openjarvis/devices/*/liveliness"
        )
        assert subscriber.history is True
        _alive(zenoh, "esp32-01")
        assert client.get_available_devices() == ("esp32-01",)

        boot = _uuid4()
        status = {
            "schema_version": 1,
            "id": "esp32-01-status-1",
            "type": "device.status",
            "device_id": "esp32-01",
            "boot_id": boot,
            "timestamp_ms": 99,
            "payload": {
                "firmware_version": "0.1.0",
                "wifi_connected": True,
                "temperature_sensor": "ready",
            },
        }
        zenoh.session.emit("openjarvis/devices/esp32-01/status", _json_bytes(status))
        observed = client.get_device_status("esp32-01")
        assert observed is not None
        assert observed.boot_id == boot
        assert observed.firmware_version == "0.1.0"
        assert observed.wifi_connected is True
        assert observed.timestamp_ms == 99
        assert observed.available is True

        _alive(zenoh, "esp32-01", kind=_SampleKind.DELETE)
        assert client.get_available_devices() == ()
        assert client.get_device_status("esp32-01").available is False
        assert any(
            sub.key == "openjarvis/devices/*/liveliness"
            for sub in zenoh.session.subscribers
        )
    finally:
        client.close()


def test_correlates_responses_and_ignores_wrong_fields_and_duplicates() -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    try:
        thread, done, outcome, request = _start_command(client, "esp32-01")
        wrong = json.loads(_response(request))
        wrong["sequence"] += 1
        zenoh.session.emit(
            "openjarvis/devices/esp32-01/commands/response", _json_bytes(wrong)
        )
        assert not done.wait(0.02)
        response = _response(request)
        zenoh.session.emit("openjarvis/devices/esp32-01/commands/response", response)
        assert done.wait(1)
        thread.join()
        assert outcome["result"].request_id == request["id"]
        zenoh.session.emit("openjarvis/devices/esp32-01/commands/response", response)
        assert "error" not in outcome
    finally:
        client.close()


def test_multiple_devices_complete_out_of_order_and_one_per_device_is_enforced() -> (
    None
):
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    _alive(zenoh, "esp32-02")
    try:
        first = _start_command(client, "esp32-01")
        second = _start_command(client, "esp32-02")
        with pytest.raises(RequestInProgressError):
            client.send_command("esp32-01", "test.run", {})

        zenoh.session.emit(
            "openjarvis/devices/esp32-02/commands/response",
            _response(second[3]),
        )
        zenoh.session.emit(
            "openjarvis/devices/esp32-01/commands/response",
            _response(first[3]),
        )
        assert first[1].wait(1) and second[1].wait(1)
        first[0].join()
        second[0].join()
        assert first[2]["result"].device_id == "esp32-01"
        assert second[2]["result"].device_id == "esp32-02"
    finally:
        client.close()


def test_timeout_does_not_retry_and_late_response_is_ignored() -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    try:
        thread, done, outcome, request = _start_command(client, "esp32-01", 0.03)
        assert done.wait(1)
        thread.join()
        assert isinstance(outcome["error"], RequestTimeoutError)
        publisher = zenoh.session.publishers[
            "openjarvis/devices/esp32-01/commands/request"
        ]
        assert len(publisher.payloads) == 1
        zenoh.session.emit(
            "openjarvis/devices/esp32-01/commands/response", _response(request)
        )
        assert len(publisher.payloads) == 1
    finally:
        client.close()


def test_device_disappearance_fails_pending_request_and_new_call_is_unavailable() -> (
    None
):
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    try:
        thread, done, outcome, _request = _start_command(client, "esp32-01")
        _alive(zenoh, "esp32-01", kind=_SampleKind.DELETE)
        assert done.wait(1)
        thread.join()
        assert isinstance(outcome["error"], DeviceUnavailableError)
        with pytest.raises(DeviceUnavailableError):
            client.send_command("esp32-01", "test.run", {})
    finally:
        client.close()


def test_boot_change_marks_pending_command_execution_unknown() -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    try:
        old_boot = _uuid4()
        status = {
            "schema_version": 1,
            "id": "esp32-01-status-a",
            "type": "device.status",
            "device_id": "esp32-01",
            "boot_id": old_boot,
            "timestamp_ms": 1,
            "payload": {
                "firmware_version": "0.1.0",
                "wifi_connected": True,
                "temperature_sensor": "ready",
            },
        }
        zenoh.session.emit("openjarvis/devices/esp32-01/status", _json_bytes(status))
        thread, done, outcome, _request = _start_command(client, "esp32-01")
        status["id"] = "esp32-01-status-b"
        status["boot_id"] = _uuid4()
        status["timestamp_ms"] = 2
        zenoh.session.emit("openjarvis/devices/esp32-01/status", _json_bytes(status))
        assert done.wait(1)
        thread.join()
        assert isinstance(outcome["error"], ExecutionOutcomeUnknownError)
    finally:
        client.close()


@pytest.mark.parametrize("code", ["INVALID_ARGUMENT", "STALE_SESSION", "SESSION_LIMIT"])
def test_firmware_rejection_is_explicit(code) -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    try:
        thread, done, outcome, request = _start_command(client, "esp32-01")
        rejected = json.loads(_response(request))
        del rejected["payload"]
        rejected["error"] = {"code": code, "message": "rejected"}
        zenoh.session.emit(
            "openjarvis/devices/esp32-01/commands/response", _json_bytes(rejected)
        )
        assert done.wait(1)
        thread.join()
        assert isinstance(outcome["error"], CommandRejectedError)
        assert outcome["error"].code == code
        # No automatic retry, and the rejection does not block the device.
        assert len(zenoh.session.publishers[_REQUEST].payloads) == 1
        next_request = _assert_next_command_succeeds(client, zenoh)
        assert next_request["session_id"] == request["session_id"]
    finally:
        client.close()


def test_clients_of_one_process_share_the_session_and_sequence() -> None:
    first, first_zenoh = _make_client()
    second, second_zenoh = _make_client()
    _alive(first_zenoh, "esp32-01")
    _alive(second_zenoh, "esp32-01")
    try:
        before = _assert_next_command_succeeds(first, first_zenoh)
        thread, done, outcome, request = _start_command(second, "esp32-01")
        assert request["session_id"] == before["session_id"]
        assert request["sequence"] == before["sequence"] + 1
        with pytest.raises(RequestInProgressError):
            first.send_command("esp32-01", "test.run", {})
        second_zenoh.session.emit(_RESPONSE, _response(request))
        assert done.wait(1)
        thread.join()
        assert "error" not in outcome
    finally:
        first.close()
        second.close()


def test_device_execution_failure_preserves_firmware_error_code() -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    try:
        thread, done, outcome, request = _start_command(client, "esp32-01")
        failure = {
            "schema_version": 1,
            "id": request["id"],
            "type": "command.response",
            "device_id": request["device_id"],
            "session_id": request["session_id"],
            "sequence": request["sequence"],
            "boot_id": _uuid4(),
            "timestamp_ms": 4,
            "error": {"code": "SENSOR_READ_FAILED", "message": "read failed"},
        }
        zenoh.session.emit(
            "openjarvis/devices/esp32-01/commands/response", _json_bytes(failure)
        )
        assert done.wait(1)
        thread.join()
        from openjarvis_esp32_host import CommandExecutionFailedError

        assert isinstance(outcome["error"], CommandExecutionFailedError)
        assert outcome["error"].code == "SENSOR_READ_FAILED"
    finally:
        client.close()


def test_close_explicitly_fails_pending_and_closes_entities() -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    thread, done, outcome, _request = _start_command(client, "esp32-01")
    client.close()
    assert done.wait(1)
    thread.join()
    assert isinstance(outcome["error"], CommunicationError)
    assert zenoh.session.closed
    with pytest.raises(CommunicationError, match="closed"):
        client.get_available_devices()


_REQUEST = "openjarvis/devices/esp32-01/commands/request"
_RESPONSE = "openjarvis/devices/esp32-01/commands/response"
_STATUS = "openjarvis/devices/esp32-01/status"
_TEMPERATURE = "openjarvis/devices/esp32-01/telemetry/temperature"


def _telemetry(**changes) -> dict:
    message = {
        "schema_version": 1,
        "id": "esp32-01-temperature-18",
        "type": "temperature.telemetry",
        "device_id": "esp32-01",
        "boot_id": "c12e96d7-0631-41c1-8c31-f025df2dc130",
        "timestamp_ms": 125500,
        "payload": {"temperature_c": 23.8},
    }
    return {**message, **changes}


def _status(boot_id: str) -> dict:
    # The payload published by the current firmware.
    return _telemetry(
        id="esp32-01-1",
        type="device.status",
        boot_id=boot_id,
        payload={
            "firmware_version": "0.2.0",
            "wifi_connected": True,
            "temperature_sensor": "unavailable",
        },
    )


def _errors(caplog) -> list[tuple]:
    return [
        (record.device_id, record.message_type, record.reason)
        for record in caplog.records
        if hasattr(record, "reason")
    ]


def test_temperature_readings_are_delivered_until_the_subscription_is_closed() -> None:
    client, zenoh = _make_client()
    readings: list[TemperatureReading] = []
    try:
        subscription = client.subscribe_temperature("esp32-01", readings.append)
        assert zenoh.session.subscribers[-1].key == _TEMPERATURE
        zenoh.session.emit(_TEMPERATURE, _json_bytes(_telemetry()))
        assert readings == [
            TemperatureReading(
                message_id="esp32-01-temperature-18",
                device_id="esp32-01",
                boot_id="c12e96d7-0631-41c1-8c31-f025df2dc130",
                timestamp_ms=125500,
                temperature_c=23.8,
            )
        ]
        for value in (-10, 0, 2**63):
            message = _telemetry(payload={"temperature_c": value})
            zenoh.session.emit(_TEMPERATURE, _json_bytes(message))
            assert readings[-1].temperature_c == value
            assert isinstance(readings[-1].temperature_c, float)

        entity = zenoh.session.subscribers[-1]
        subscription.close()
        subscription.close()
        assert entity.undeclared
        entity.handler(_Sample(_TEMPERATURE, _json_bytes(_telemetry()), None))
        assert len(readings) == 4
    finally:
        client.close()


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (b"{", "malformed JSON"),
        (b"\xff", "malformed JSON"),
        (b"", "malformed JSON"),
        (b"[]", "message is not a JSON object"),
        (_json_bytes(_telemetry(id="x" * 512)), "message exceeds 512 bytes"),
        (_json_bytes(_telemetry(schema_version=2)), "unsupported schema_version"),
        (_json_bytes(_telemetry(schema_version=True)), "invalid schema_version"),
        (_json_bytes(_telemetry(schema_version="1")), "invalid schema_version"),
        (_json_bytes(_telemetry(type="device.status")), "unexpected type"),
        (_json_bytes(_telemetry(type=[])), "unexpected type"),
        (
            _json_bytes(_telemetry(device_id="esp32-02")),
            "device_id does not match the key",
        ),
        (_json_bytes(_telemetry(id="")), "invalid id"),
        (_json_bytes(_telemetry(boot_id="boot")), "invalid boot_id"),
        (_json_bytes(_telemetry(timestamp_ms=-1)), "invalid timestamp_ms"),
        (_json_bytes(_telemetry(timestamp_ms=1.5)), "invalid timestamp_ms"),
        (_json_bytes(_telemetry(timestamp_ms=2**64)), "invalid timestamp_ms"),
        (_json_bytes(_telemetry(payload=23.8)), "invalid payload"),
        (_json_bytes(_telemetry(payload={})), "invalid temperature_c"),
        (
            _json_bytes(_telemetry(payload={"temperature_c": "23.8"})),
            "invalid temperature_c",
        ),
        (
            _json_bytes(_telemetry(payload={"temperature_c": True})),
            "invalid temperature_c",
        ),
        (
            _json_bytes(_telemetry(payload={"temperature_c": None})),
            "invalid temperature_c",
        ),
        (
            _json_bytes(_telemetry(payload={"temperature_c": float("nan")})),
            "malformed JSON",
        ),
        (
            _json_bytes(_telemetry()).replace(b"23.8", b"1e999"),
            "invalid temperature_c",
        ),
        (
            _json_bytes(_telemetry()).replace(b"23.8", b"9" * 310),
            None,
        ),
    ],
)
def test_invalid_telemetry_is_recorded_and_not_delivered(caplog, raw, reason) -> None:
    client, zenoh = _make_client()
    readings: list[TemperatureReading] = []
    try:
        client.subscribe_temperature("esp32-01", readings.append)
        zenoh.session.emit(_TEMPERATURE, raw)
        assert readings == []
        if reason is None:  # Too large for the size limit or for a float.
            assert len(_errors(caplog)) == 1
        else:
            assert _errors(caplog) == [("esp32-01", "temperature.telemetry", reason)]
        zenoh.session.emit(_TEMPERATURE, _json_bytes(_telemetry()))
        assert len(readings) == 1
    finally:
        client.close()


def test_temperature_callback_errors_do_not_stop_delivery(caplog) -> None:
    client, zenoh = _make_client()
    readings: list[TemperatureReading] = []

    def callback(reading: TemperatureReading) -> None:
        readings.append(reading)
        raise RuntimeError("application error")

    try:
        client.subscribe_temperature("esp32-01", callback)
        zenoh.session.emit(_TEMPERATURE, _json_bytes(_telemetry()))
        zenoh.session.emit(_TEMPERATURE, _json_bytes(_telemetry()))
        assert len(readings) == 2
        assert "Temperature callback failed" in caplog.text
    finally:
        client.close()


def test_temperature_subscription_arguments_and_client_close() -> None:
    client, zenoh = _make_client()
    subscription = client.subscribe_temperature("esp32-01", lambda reading: None)
    entity = zenoh.session.subscribers[-1]
    with pytest.raises(InvalidRequestError):
        client.subscribe_temperature("esp32/*", lambda reading: None)
    with pytest.raises(TypeError):
        client.subscribe_temperature("esp32-01", None)
    client.close()
    assert entity.undeclared
    subscription.close()
    with pytest.raises(CommunicationError, match="closed"):
        client.subscribe_temperature("esp32-01", lambda reading: None)


def test_new_boot_id_in_telemetry_marks_pending_command_unknown() -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    try:
        client.subscribe_temperature("esp32-01", lambda reading: None)
        zenoh.session.emit(_TEMPERATURE, _json_bytes(_telemetry()))
        thread, done, outcome, _ = _start_command(client, "esp32-01")
        zenoh.session.emit(_TEMPERATURE, _json_bytes(_telemetry()))
        assert not done.is_set()
        zenoh.session.emit(_TEMPERATURE, _json_bytes(_telemetry(boot_id=_uuid4())))
        assert done.wait(1)
        thread.join()
        assert isinstance(outcome["error"], ExecutionOutcomeUnknownError)
    finally:
        client.close()


class _SlowPublication:
    """Replaces the clock and put(), so publishing takes ``duration`` seconds."""

    def __init__(self, monkeypatch, duration: float, action=lambda request: None):
        self.now = 1000.0
        self.waits: list[float] = []
        slow = self

        class RecordingEvent(threading.Event):
            def wait(self, timeout=None):
                slow.waits.append(timeout)
                return self.is_set()

        def put(publisher, payload) -> None:
            publisher.payloads.append(payload)
            slow.now += duration
            action(json.loads(payload))

        monkeypatch.setattr(
            _client_module, "time", SimpleNamespace(monotonic=lambda: slow.now)
        )
        monkeypatch.setattr(
            _client_module, "threading", SimpleNamespace(Event=RecordingEvent)
        )
        monkeypatch.setattr(_Publisher, "put", put)


@pytest.mark.parametrize(("duration", "remaining"), [(0.75, 1.25), (5.0, 0.0)])
def test_publication_time_counts_against_the_timeout(
    monkeypatch, duration, remaining
) -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    try:
        with monkeypatch.context() as patch:
            slow = _SlowPublication(patch, duration)
            with pytest.raises(RequestTimeoutError):
                client.send_command("esp32-01", "test.run", {}, timeout=2)
        assert slow.waits == [remaining]
        assert len(zenoh.session.publishers[_REQUEST].payloads) == 1
        _assert_next_command_succeeds(client, zenoh)
    finally:
        client.close()


def test_outcome_known_before_a_late_publication_returns_is_kept(monkeypatch) -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")

    def respond(request: dict) -> None:
        zenoh.session.emit(_RESPONSE, _response(request))

    def disappear(request: dict) -> None:
        _alive(zenoh, "esp32-01", _SampleKind.DELETE)

    try:
        with monkeypatch.context() as patch:
            _SlowPublication(patch, 5, respond)
            assert client.send_command("esp32-01", "test.run", {}, timeout=2)
        with monkeypatch.context() as patch:
            _SlowPublication(patch, 5, disappear)
            with pytest.raises(DeviceUnavailableError):
                client.send_command("esp32-01", "test.run", {}, timeout=2)
    finally:
        client.close()


@pytest.mark.parametrize("duration", [0.0, 5.0])
def test_publication_error_is_reported_even_after_the_deadline(
    monkeypatch, duration
) -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    failure = RuntimeError("network unavailable")

    def fail(request: dict) -> None:
        raise failure

    try:
        with monkeypatch.context() as patch:
            _SlowPublication(patch, duration, fail)
            with pytest.raises(CommunicationError, match="network") as caught:
                client.send_command("esp32-01", "test.run", {}, timeout=2)
        assert caught.value.__cause__ is failure
        _assert_next_command_succeeds(client, zenoh)
    finally:
        client.close()


class _InterruptedEvent(threading.Event):
    """Raises KeyboardInterrupt from wait(), as Ctrl+C does."""

    before = staticmethod(lambda: None)

    def wait(self, timeout=None):
        self.before()
        raise KeyboardInterrupt


def _assert_next_command_succeeds(client, zenoh) -> dict:
    thread, done, outcome, request = _start_command(client, "esp32-01")
    zenoh.session.emit(_RESPONSE, _response(request))
    assert done.wait(1)
    thread.join()
    assert "error" not in outcome
    return request


def test_interrupted_wait_releases_the_device(monkeypatch) -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    try:
        with monkeypatch.context() as patch:
            patch.setattr(
                _client_module, "threading", SimpleNamespace(Event=_InterruptedEvent)
            )
            with pytest.raises(KeyboardInterrupt):
                client.send_command("esp32-01", "test.run", {})
        publisher = zenoh.session.publishers[
            "openjarvis/devices/esp32-01/commands/request"
        ]
        interrupted = json.loads(publisher.payloads[0])
        # A late response to the interrupted command must not affect the next one.
        thread, done, outcome, request = _start_command(client, "esp32-01")
        assert request["sequence"] == interrupted["sequence"] + 1
        zenoh.session.emit(_RESPONSE, _response(interrupted))
        assert not done.is_set()
        zenoh.session.emit(_RESPONSE, _response(request))
        assert done.wait(1)
        thread.join()
        assert outcome["result"].request_id == request["id"]
    finally:
        client.close()


@pytest.mark.skipif(
    not hasattr(signal, "pthread_kill"), reason="requires POSIX signals"
)
def test_real_interrupt_signal_releases_the_device() -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    key = "openjarvis/devices/esp32-01/commands/request"
    publisher = zenoh.session.declare_publisher(key, reliability=_Reliability.RELIABLE)
    client._request_publishers["esp32-01"] = publisher

    def interrupt() -> None:
        assert publisher.published.wait(5)
        signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)

    helper = threading.Thread(target=interrupt)
    helper.start()
    try:
        with pytest.raises(KeyboardInterrupt):
            client.send_command("esp32-01", "test.run", {}, timeout=5)
        helper.join()
        _assert_next_command_succeeds(client, zenoh)
    finally:
        client.close()


def test_interrupt_during_publication_releases_the_device(monkeypatch) -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")

    def interrupted_put(self, payload) -> None:
        raise KeyboardInterrupt

    try:
        with monkeypatch.context() as patch:
            patch.setattr(_Publisher, "put", interrupted_put)
            with pytest.raises(KeyboardInterrupt):
                client.send_command("esp32-01", "test.run", {})
        _assert_next_command_succeeds(client, zenoh)
    finally:
        client.close()


def test_interrupt_while_the_client_closes(monkeypatch) -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    with monkeypatch.context() as patch:
        patch.setattr(
            _client_module, "threading", SimpleNamespace(Event=_InterruptedEvent)
        )
        patch.setattr(_InterruptedEvent, "before", staticmethod(client.close))
        with pytest.raises(KeyboardInterrupt):
            client.send_command("esp32-01", "test.run", {})
    assert zenoh.session.closed
    # The process-wide state is released too, so a new client can send.
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    try:
        _assert_next_command_succeeds(client, zenoh)
    finally:
        client.close()


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        (
            "id",
            "0bb19e8e-28d9-4c4a-9b01-f05d156cd456",
            "response does not match the pending request: id",
        ),
        (
            "session_id",
            "e55e5131-9696-4057-a45d-eefc2baf02ad",
            "response does not match the pending request: session_id",
        ),
        (
            "sequence",
            4294967295,
            "response does not match the pending request: sequence",
        ),
        ("device_id", "esp32-02", "device_id does not match the key"),
        ("session_id", None, "invalid session_id"),
        ("sequence", "1", "invalid sequence"),
        ("schema_version", 2, "unsupported schema_version"),
        ("payload", [], "invalid payload"),
        (
            "error",
            {"code": "INVALID_ARGUMENT", "message": "both"},
            "response must contain either payload or error",
        ),
    ],
)
def test_rejected_response_keeps_the_command_pending(
    caplog, field, value, reason
) -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    try:
        thread, done, outcome, request = _start_command(client, "esp32-01")
        response = {**json.loads(_response(request)), field: value}
        zenoh.session.emit(_RESPONSE, _json_bytes(response))
        assert not done.is_set()
        assert _errors(caplog) == [("esp32-01", "command.response", reason)]

        zenoh.session.emit(_RESPONSE, _response(request))
        assert done.wait(1)
        thread.join()
        assert outcome["result"].request_id == request["id"]
    finally:
        client.close()


def test_rejected_response_does_not_extend_the_timeout() -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    try:
        thread, done, outcome, request = _start_command(client, "esp32-01", 0.05)
        wrong = {**json.loads(_response(request)), "sequence": 99}
        zenoh.session.emit(_RESPONSE, _json_bytes(wrong))
        assert done.wait(1)
        thread.join()
        assert isinstance(outcome["error"], RequestTimeoutError)
    finally:
        client.close()


def test_unrelated_responses_are_not_protocol_errors(caplog) -> None:
    client, zenoh = _make_client()
    _alive(zenoh, "esp32-01")
    other_host = {
        "id": _uuid4(),
        "device_id": "esp32-01",
        "session_id": _uuid4(),
        "sequence": 1,
    }
    try:
        zenoh.session.emit(_RESPONSE, _response(other_host))
        request = _assert_next_command_succeeds(client, zenoh)
        thread, done, _, pending = _start_command(client, "esp32-01")
        zenoh.session.emit(_RESPONSE, _response(other_host))
        zenoh.session.emit(_RESPONSE, _response(request))  # Repeated response.
        assert not done.is_set()
        zenoh.session.emit(_RESPONSE, _response(pending))
        assert done.wait(1)
        thread.join()
        assert _errors(caplog) == []
    finally:
        client.close()


def test_invalid_status_is_recorded_without_updating_the_device(caplog) -> None:
    client, zenoh = _make_client()
    boot = _uuid4()
    try:
        zenoh.session.emit(_STATUS, _json_bytes(_status(boot)))
        assert client.get_device_status("esp32-01").boot_id == boot
        invalid = _status(_uuid4())
        invalid["payload"] = {
            "firmware_version": "9.9.9",
            "wifi_connected": True,
            "available": "secret-value",
        }
        with caplog.at_level(logging.DEBUG):
            zenoh.session.emit(_STATUS, _json_bytes(invalid))
            zenoh.session.emit(_STATUS, _json_bytes(invalid))
        assert client.get_device_status("esp32-01").boot_id == boot
        # Repeated errors are logged once, and never quote the message.
        assert _errors(caplog) == [
            ("esp32-01", "device.status", "invalid temperature_sensor")
        ]
        assert "secret-value" not in caplog.text
        invalid["payload"]["temperature_sensor"] = []
        zenoh.session.emit(_STATUS, _json_bytes(invalid))
        assert client.get_device_status("esp32-01").boot_id == boot
    finally:
        client.close()


def test_invalid_device_ids_in_keys_are_recorded_without_the_id(caplog) -> None:
    client, zenoh = _make_client()
    try:
        zenoh.session.emit("openjarvis/devices/bad id/status", b"{}")
        zenoh.session.emit("openjarvis/devices/bad id/liveliness", b"")
        assert client.get_available_devices() == ()
        assert _errors(caplog) == [
            (None, "device.status", "invalid device ID in key"),
            (None, "liveliness", "invalid device ID in key"),
        ]
        assert "bad id" not in caplog.text
    finally:
        client.close()
