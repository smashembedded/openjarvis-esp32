"""Run a local Zenoh router using the pinned eclipse-zenoh package.

Usage: python tests/integration/zenoh_router.py [--port 7447]
"""

from __future__ import annotations

import argparse
import json
import threading

import zenoh


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a loopback-only Zenoh router.")
    parser.add_argument("--port", type=int, default=7447)
    endpoint = f"tcp/127.0.0.1:{parser.parse_args().port}"

    config = zenoh.Config()
    config.insert_json5("mode", json.dumps("router"))
    config.insert_json5("listen/endpoints", json.dumps([endpoint]))
    config.insert_json5("scouting/multicast/enabled", "false")
    with zenoh.open(config):
        print(f"Zenoh router listening on {endpoint}", flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
