from __future__ import annotations

import logging

from openjarvis_esp32_host.protocol_log import ProtocolErrorLog


def _make_log(max_entries: int = 256):
    time = [0.0]
    log = ProtocolErrorLog(
        logging.getLogger("test"),
        interval=60,
        max_entries=max_entries,
        clock=lambda: time[0],
    )
    return log, time


def test_repeated_errors_are_counted_and_logged_once_per_interval(caplog) -> None:
    log, time = _make_log()
    for _ in range(1000):
        log.record("esp32-01", "device.status", "malformed JSON")
    assert len(caplog.records) == 1
    time[0] = 59.9
    log.record("esp32-01", "device.status", "malformed JSON")
    assert len(caplog.records) == 1
    time[0] = 60
    log.record("esp32-01", "device.status", "malformed JSON")
    assert [record.suppressed for record in caplog.records] == [0, 1000]
    record = caplog.records[-1]
    assert record.levelno == logging.WARNING
    assert (record.device_id, record.message_type, record.reason) == (
        "esp32-01",
        "device.status",
        "malformed JSON",
    )
    assert record.getMessage() == (
        "Protocol error: device=esp32-01 type=device.status "
        "reason=malformed JSON suppressed=1000"
    )


def test_distinct_errors_are_logged_separately(caplog) -> None:
    log, _ = _make_log()
    log.record("esp32-01", "device.status", "malformed JSON")
    log.record("esp32-02", "device.status", "malformed JSON")
    log.record("esp32-01", "command.response", "malformed JSON")
    log.record("esp32-01", "device.status", "invalid id")
    assert len(caplog.records) == 4


def test_many_distinct_sources_cannot_flood_the_log(caplog) -> None:
    log, time = _make_log(max_entries=10)
    for number in range(1000):
        log.record(f"device-{number}", "device.status", "malformed JSON")
    assert len(caplog.records) == 11
    assert caplog.records[-1].reason == "too many distinct protocol errors"
    assert len(log._entries) == 11
    time[0] = 60  # Expired entries make room again.
    log.record("new-device", "device.status", "malformed JSON")
    assert caplog.records[-1].device_id == "new-device"
    assert len(log._entries) == 1
