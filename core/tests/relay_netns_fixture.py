"""Test harness run inside its own network namespace: the Core's launcher opens the relay on a real private (non-loopback) address with Atlas's own
certificate, and reports it; it stays up until its input closes. A device process in the same namespace then reaches it over that address.

Arguments: Core socket, identity folder. Then one JSON command per line on standard input.
"""

from __future__ import annotations

import base64
import fcntl
import json
import socket
import struct
import sys
from datetime import datetime
from pathlib import Path

from atlas_client import AtlasClient, ClientError
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from atlas_core.serve import _start_relay

ADDRESS = "10.77.0.1"


def _interface(name: str, address: str, mask: str) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as control:
        for request, value in ((0x8916, address), (0x891C, mask)):  # SIOCSIFADDR, SIOCSIFNETMASK
            sockaddr = struct.pack("HH4s8x", socket.AF_INET, 0, socket.inet_aton(value))
            fcntl.ioctl(control, request, struct.pack("16s16s", name.encode(), sockaddr))


def _up(name: str) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as control:
        fcntl.ioctl(control, 0x8914, struct.pack("16sH22x", name.encode(), 0x1 | 0x40))  # SIOCSIFFLAGS: up, running


def main() -> int:
    core_socket, folder = Path(sys.argv[1]), Path(sys.argv[2])
    _up("lo")
    _interface("lo:1", ADDRESS, "255.255.255.0")
    relay = _start_relay(f"{ADDRESS}:8765", core_socket, identity_dir=folder)
    if relay is None:
        return 2
    print(json.dumps({"pinned": relay.pinned_sha256, "tls": relay.tls is not None}), flush=True)
    device = None
    for line in sys.stdin:
        command = json.loads(line)
        reply: dict[str, object]
        try:
            if command["op"] == "pair":
                key = Ed25519PrivateKey.generate()
                now = datetime.fromisoformat(command["now"])
                base = AtlasClient("unused", key, command["device"], clock=lambda now=now: now)
                device = base.over_relay(ADDRESS, 8765, command["pin"])
                public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
                device.pair_device(command["code"], command["device"], "Synthetic phone", public, "nonce-0123456789abcdef")
                reply = {"ok": True}
            elif command["op"] == "plain":
                with socket.create_connection((ADDRESS, 8765), timeout=5) as raw:
                    raw.sendall(b"GET /v1/version HTTP/1.1\r\nHost: atlas\r\n\r\n")
                    reply = {"received": raw.recv(100).decode("latin-1")}
            else:
                reply = {"ok": True, "value": device.sync([])}
        except ClientError as error:
            reply = {"ok": False, "code": error.code}
        except OSError as error:
            reply = {"ok": False, "code": type(error).__name__}
        print(json.dumps(reply), flush=True)
    relay.close()
    return 0


raise SystemExit(main())
