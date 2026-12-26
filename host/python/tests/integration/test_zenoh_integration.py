"""Client tests against a real local Zenoh router and a simulated device.

They verify Zenoh behavior, not the ESP32 firmware or physical hardware.
"""

from __future__ import annotations

import json
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import zenoh

from openjarvis_esp32_host import (
    CommandResult,
    CommunicationError,
    DeviceUnavailableError,
    ExecutionOutcomeUnknownError,
    RequestTimeoutError,
    TemperatureReading,
    ZenohClient,
    ZenohClientConfig,
    ZenohConnectionError,
)

pytestmark = pytest.mark.integration

_ROUTER = Path(__file__).with_name("zenoh_router.py")


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _wait_until(condition: Callable[[], bool], timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition was not met in time"
        time.sleep(0.01)


class _Router:
    def __init__(self) -> None:
        self.port = _free_port()
        self.endpoint = f"tcp/127.0.0.1:{self.port}"
        self.start()

    def start(self) -> None:
        self._process = subprocess.Popen(
            [sys.executable, str(_ROUTER), "--port", str(self.port)],
            stdout=subprocess.PIPE,
            text=True,
        )
        line = self._process.stdout.readline()
        assert "listening" in line, "the Zenoh router did not start"

    def freeze(self) -> None:
        self._process.send_signal(signal.SIGSTOP)

    def resume(self) -> None:
        self._process.send_signal(signal.SIGCONT)

    def stop(self) -> None:
        self._process.kill()
        self._process.wait()
        self._process.stdout.close()


class _SimulatedDevice:
    """Publishes and answers the messages defined by the protocol."""

    def __init__(self, router: _Router, device_id: str | None = None) -> None:
        self.device_id = device_id or f"sim-{uuid.uuid4()}"
        self.boot_id = str(uuid.uuid4())
        self.answers = True
        self.requests: list[dict] = []
        self._messages = 0
        config = zenoh.Config()
        config.insert_json5("mode", json.dumps("client"))
        config.insert_json5("connect/endpoints", json.dumps([router.endpoint]))
        self._session = zenoh.open(config)
        self._prefix = f"openjarvis/devices/{self.device_id}"
        reliable = zenoh.Reliability.RELIABLE
        self._responses = self._session.declare_publisher(
            f"{self._prefix}/commands/response", reliability=reliable
        )
        self._status = self._session.declare_publisher(
            f"{self._prefix}/status", reliability=reliable
        )
        self._temperature = self._session.declare_publisher(
            f"{self._prefix}/telemetry/temperature",
            reliability=zenoh.Reliability.BEST_EFFORT,
            congestion_control=zenoh.CongestionControl.DROP,
        )
        self._requests = self._session.declare_subscriber(
            f"{self._prefix}/commands/request", self._on_request
        )
        self.connect()

    def connect(self) -> None:
        self._token = self._session.liveliness().declare_token(
            f"{self._prefix}/liveliness"
        )

    def disconnect(self) -> None:
        self._token.undeclare()

    def close(self) -> None:
        self._session.close()

    def _message(self, message_type: str, message_id: str, **fields) -> bytes:
        return json.dumps(
            {
                "schema_version": 1,
                "id": message_id,
                "type": message_type,
                "device_id": self.device_id,
                "boot_id": self.boot_id,
                "timestamp_ms": time.monotonic_ns() // 1_000_000,
                **fields,
            }
        ).encode()

    def _next_id(self) -> str:
        self._messages += 1
        return f"{self.device_id}-{self._messages}"

    def _on_request(self, sample: zenoh.Sample) -> None:
        request = json.loads(sample.payload.to_bytes())
        self.requests.append(request)
        if self.answers:
            self.respond(request)

    def respond(self, request: dict, **changes) -> None:
        fields = {
            "session_id": request["session_id"],
            "sequence": request["sequence"],
            "payload": {"operation": "led.set", "state": "applied"},
            **changes,
        }
        self._responses.put(self._message("command.response", request["id"], **fields))

    def publish_status(self) -> None:
        payload = {
            "firmware_version": "0.2.0",
            "wifi_connected": True,
            "temperature_sensor": "unavailable",
        }
        self._status.put(
            self._message("device.status", self._next_id(), payload=payload)
        )

    def publish_temperature(self, value: object) -> None:
        self._temperature.put(
            self._message(
                "temperature.telemetry",
                self._next_id(),
                payload={"temperature_c": value},
            )
        )


class _Command:
    """Runs one command in a thread so that the test can act while it is pending."""

    def __init__(
        self, client: ZenohClient, device: _SimulatedDevice, timeout: float = 15.0
    ) -> None:
        self.result: CommandResult | None = None
        self.error: Exception | None = None
        sent = len(device.requests)

        def run() -> None:
            try:
                self.result = _send(client, device, timeout)
            except Exception as exc:  # checked by the test thread
                self.error = exc

        self._thread = threading.Thread(target=run)
        self._thread.start()
        _wait_until(lambda: len(device.requests) > sent)
        self.request = device.requests[-1]

    @property
    def pending(self) -> bool:
        return self._thread.is_alive()

    def join(self) -> None:
        self._thread.join(20)
        assert not self._thread.is_alive()


def _send(
    client: ZenohClient, device: _SimulatedDevice, timeout: float = 5.0
) -> CommandResult:
    return client.send_command(
        device.device_id, "led.set", {"on": False}, timeout=timeout
    )


def _is_available(client: ZenohClient, device: _SimulatedDevice) -> bool:
    return device.device_id in client.get_available_devices()


@pytest.fixture
def router() -> Iterator[_Router]:
    instance = _Router()
    yield instance
    instance.stop()


@pytest.fixture
def device(router: _Router) -> Iterator[_SimulatedDevice]:
    instance = _SimulatedDevice(router)
    yield instance
    instance.close()


@pytest.fixture
def client(router: _Router, device: _SimulatedDevice) -> Iterator[ZenohClient]:
    # The device is declared first, so every test starts with a device already online.
    config = ZenohClientConfig(connect_endpoints=(router.endpoint,))
    with ZenohClient(config) as instance:
        _wait_until(lambda: _is_available(instance, device))
        yield instance


def test_discovers_device_already_online(client, device) -> None:
    assert client.get_available_devices() == (device.device_id,)
    # Status is not retained: it is unknown until the device publishes it again.
    assert client.get_device_status(device.device_id) is None
    device.publish_status()
    _wait_until(lambda: client.get_device_status(device.device_id) is not None)
    status = client.get_device_status(device.device_id)
    assert status.boot_id == device.boot_id
    assert status.available


def test_command_responses_are_correlated(client, device) -> None:
    for sequence in (1, 2, 3):
        result = _send(client, device)
        request = device.requests[-1]
        assert result.request_id == request["id"]
        assert result.sequence == request["sequence"] == sequence
        assert result.session_id == request["session_id"] == client.session_id

    device.answers = False
    command = _Command(client, device)
    device.respond(command.request, sequence=999)
    device.respond(command.request, session_id=str(uuid.uuid4()))
    device.respond({**command.request, "id": str(uuid.uuid4())})
    # Messages on one key stay in order, so the valid response arrives last.
    device.respond(command.request, payload={"operation": "led.set", "state": "last"})
    command.join()
    assert command.error is None
    assert command.result.payload["state"] == "last"


def test_concurrent_requests_to_several_devices(router, client, device) -> None:
    devices = [device, *(_SimulatedDevice(router) for _ in range(3))]
    try:
        _wait_until(lambda: len(client.get_available_devices()) == 4)
        results: dict[str, list[int]] = {item.device_id: [] for item in devices}
        errors: list[Exception] = []

        def run(target: _SimulatedDevice) -> None:
            try:
                for _ in range(50):
                    result = _send(client, target)
                    assert result.device_id == target.device_id
                    results[target.device_id].append(result.sequence)
                    target.publish_status()
            except Exception as exc:  # checked by the test thread
                errors.append(exc)

        threads = [threading.Thread(target=run, args=(item,)) for item in devices]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
            assert not thread.is_alive()
        assert errors == []
        assert all(values == list(range(1, 51)) for values in results.values())
    finally:
        for item in devices[1:]:
            item.close()


def test_device_disappearance_fails_the_pending_command(client, device) -> None:
    device.answers = False
    command = _Command(client, device)
    device.disconnect()
    command.join()
    assert isinstance(command.error, DeviceUnavailableError)
    with pytest.raises(DeviceUnavailableError):
        _send(client, device)

    device.answers = True
    device.connect()
    _wait_until(lambda: _is_available(client, device))
    _send(client, device)


def test_router_restart_and_recovery(router, client, device) -> None:
    readings: list[TemperatureReading] = []
    client.subscribe_temperature(device.device_id, readings.append)
    before = _send(client, device)

    router.stop()
    _wait_until(lambda: not _is_available(client, device))
    with pytest.raises(DeviceUnavailableError):
        _send(client, device)

    router.start()
    _wait_until(lambda: _is_available(client, device), timeout=30)
    # The same client recovers with the same session and an increasing sequence. The
    # device token can reappear before all subscriptions are restored, so retry.
    deadline = time.monotonic() + 15
    while True:
        try:
            after = _send(client, device, timeout=1)
            break
        except RequestTimeoutError:
            assert time.monotonic() < deadline
    assert after.session_id == before.session_id
    assert after.sequence > before.sequence

    def reading_received() -> bool:
        device.publish_temperature(21.5)
        return bool(readings)

    _wait_until(reading_received)


def test_client_shutdown_during_active_command(client, device) -> None:
    device.answers = False
    command = _Command(client, device)
    started = time.monotonic()
    client.close()
    command.join()
    assert time.monotonic() - started < 5
    assert isinstance(command.error, CommunicationError)


@pytest.mark.parametrize("source", ["status", "telemetry"])
def test_reboot_during_command_has_unknown_outcome(client, device, source) -> None:
    client.subscribe_temperature(device.device_id, lambda reading: None)
    _send(client, device)  # The client now knows the current boot ID.
    device.answers = False
    command = _Command(client, device)
    device.boot_id = str(uuid.uuid4())
    if source == "status":
        device.publish_status()
    else:
        device.publish_temperature(20)
    command.join()
    assert isinstance(command.error, ExecutionOutcomeUnknownError)
    assert len(device.requests) == 2  # No automatic retry.


def test_reboot_is_not_detected_without_a_known_boot_id(client, device) -> None:
    device.answers = False
    command = _Command(client, device, timeout=1)
    device.boot_id = str(uuid.uuid4())
    device.publish_status()
    command.join()
    assert isinstance(command.error, RequestTimeoutError)


def test_timeout_and_late_response(client, device) -> None:
    device.answers = False
    with pytest.raises(RequestTimeoutError):
        _send(client, device, timeout=0.2)
    late = device.requests[-1]
    command = _Command(client, device)
    device.respond(late)
    device.respond(command.request)
    command.join()
    assert command.result.request_id == command.request["id"]


@pytest.mark.skipif(not hasattr(signal, "SIGSTOP"), reason="requires POSIX signals")
def test_blocked_publication_counts_against_the_timeout(router, client, device) -> None:
    _send(client, device)
    publisher = client._request_publishers[device.device_id]
    assert publisher.congestion_control == zenoh.CongestionControl.BLOCK

    # Fill the client's send queue while the router does not read. Zenoh sends only
    # if there is a subscriber.
    key = f"test/{uuid.uuid4()}"
    received: list[zenoh.Sample] = []
    subscriber = device._session.declare_subscriber(key, received.append)
    filler = client.session.declare_publisher(
        key, congestion_control=zenoh.CongestionControl.BLOCK
    )

    def filler_received() -> bool:
        filler.put(b"")
        return bool(received)

    _wait_until(filler_received)
    progress = [time.monotonic()]
    stop = threading.Event()

    def fill() -> None:
        while not stop.is_set():
            filler.put(bytes(8000))
            progress[0] = time.monotonic()

    thread = threading.Thread(target=fill)
    resume = threading.Timer(2, router.resume)
    router.freeze()
    try:
        progress[0] = time.monotonic()
        thread.start()
        _wait_until(lambda: time.monotonic() - progress[0] > 0.3)
        stop.set()
        resume.start()
        started = time.monotonic()
        with pytest.raises(RequestTimeoutError):
            _send(client, device, timeout=1)
        # The publication blocked until the router resumed. No second full timeout.
        assert 1.5 < time.monotonic() - started < 2.8
    finally:
        stop.set()
        router.resume()
        thread.join(10)
    subscriber.undeclare()
    # The late command was sent once, and the device is not left busy.
    _wait_until(lambda: len(device.requests) == 2)
    _send(client, device)
    assert [request["sequence"] for request in device.requests] == [1, 2, 3]


def test_temperature_telemetry(client, device) -> None:
    readings: list[TemperatureReading] = []
    subscription = client.subscribe_temperature(device.device_id, readings.append)

    def reading_received() -> bool:
        device.publish_temperature(23.8)
        return bool(readings)

    _wait_until(reading_received)
    assert readings[0].device_id == device.device_id
    assert readings[0].boot_id == device.boot_id
    assert readings[0].temperature_c == 23.8

    subscription.close()
    received = len(readings)
    device.publish_temperature(99)
    _send(client, device)
    assert len(readings) == received


def test_temperature_subscription_can_be_closed_by_its_callback(client, device) -> None:
    readings: list[TemperatureReading] = []

    def callback(reading: TemperatureReading) -> None:
        readings.append(reading)
        subscription.close()

    subscription = client.subscribe_temperature(device.device_id, callback)

    def reading_received() -> bool:
        device.publish_temperature(23.8)
        return bool(readings)

    _wait_until(reading_received)
    device.publish_temperature(23.8)
    _send(client, device)
    assert len(readings) == 1


def test_missing_router_is_reported() -> None:
    config = ZenohClientConfig(connect_endpoints=(f"tcp/127.0.0.1:{_free_port()}",))
    with pytest.raises(ZenohConnectionError):
        ZenohClient(config)
