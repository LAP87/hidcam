"""Finding the right hidraw node and moving bytes through it."""

from __future__ import annotations

import os
import select
import time
from dataclasses import dataclass
from pathlib import Path

SYSFS_HIDRAW = Path("/sys/class/hidraw")
DEFAULT_TIMEOUT = 5.0


class DeviceNotFound(Exception):
    """No hidraw node matches the requested vendor/product pair."""


class DeviceBusy(Exception):
    """The node exists but could not be opened (usually permissions)."""


@dataclass(frozen=True)
class Device:
    path: str
    name: str
    vendor: int
    product: int

    @property
    def ids(self) -> str:
        return f"{self.vendor:04x}:{self.product:04x}"


def _uevent(node: Path) -> dict[str, str]:
    """Read the sysfs uevent file into a dict."""
    try:
        text = (node / "device" / "uevent").read_text()
    except OSError:
        return {}

    values = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            values[key] = value
    return values


def _parse_hid_id(hid_id: str) -> tuple[int, int]:
    """HID_ID looks like ``0003:00002560:0000C128`` (bus:vendor:product)."""
    parts = hid_id.split(":")
    if len(parts) != 3:
        raise ValueError(f"unexpected HID_ID {hid_id!r}")
    return int(parts[1], 16), int(parts[2], 16)


def scan() -> list[Device]:
    """List every hidraw device on the system."""
    devices = []
    for node in sorted(SYSFS_HIDRAW.glob("hidraw*")):
        uevent = _uevent(node)
        try:
            vendor, product = _parse_hid_id(uevent.get("HID_ID", ""))
        except ValueError:
            continue
        devices.append(
            Device(
                path=f"/dev/{node.name}",
                name=uevent.get("HID_NAME", "unknown"),
                vendor=vendor,
                product=product,
            )
        )
    return devices


def find(vendor: int, product: int) -> Device:
    """Find the single hidraw node for a vendor/product pair."""
    matches = [d for d in scan() if d.vendor == vendor and d.product == product]

    if not matches:
        raise DeviceNotFound(f"no hidraw device with ID {vendor:04x}:{product:04x}")
    if len(matches) > 1:
        paths = ", ".join(d.path for d in matches)
        raise DeviceNotFound(
            f"{len(matches)} devices match {vendor:04x}:{product:04x} ({paths}); "
            "pick one with --device"
        )
    return matches[0]


class Channel:
    """A synchronous request/response channel over a hidraw node."""

    def __init__(self, path: str, timeout: float = DEFAULT_TIMEOUT) -> None:
        self.path = path
        self.timeout = timeout
        self._fd: int | None = None

    def __enter__(self) -> "Channel":
        try:
            self._fd = os.open(self.path, os.O_RDWR | os.O_NONBLOCK)
        except PermissionError as exc:
            raise DeviceBusy(
                f"cannot open {self.path}: {exc.strerror}. "
                "Install the udev rule from udev/99-hidcam.rules (see README)."
            ) from exc
        except OSError as exc:
            raise DeviceBusy(f"cannot open {self.path}: {exc.strerror}") from exc
        return self

    def __exit__(self, *exc_info) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def _drain(self) -> int:
        """Discard replies left over from earlier requests.

        A camera that is reconfiguring can answer after our timeout has
        expired. That stale reply would otherwise be read as the answer to the
        next request, which shifts every following exchange by one.
        """
        if self._fd is None:
            raise RuntimeError("channel is not open")

        discarded = 0
        while True:
            ready, _, _ = select.select([self._fd], [], [], 0)
            if not ready:
                return discarded
            try:
                os.read(self._fd, 256)
            except BlockingIOError:
                return discarded
            discarded += 1

    def transact(self, report: bytes, expect: tuple[int, int] | None = None) -> bytes:
        """Write one report and return the matching reply.

        When ``expect`` is given, replies that belong to another command are
        discarded and the wait continues until the deadline.
        """
        if self._fd is None:
            raise RuntimeError("channel is not open")

        self._drain()
        os.write(self._fd, report)

        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"{self.path} did not answer within {self.timeout}s")

            ready, _, _ = select.select([self._fd], [], [], remaining)
            if not ready:
                raise TimeoutError(f"{self.path} did not answer within {self.timeout}s")

            reply = os.read(self._fd, len(report))
            if expect is None:
                return reply
            if tuple(reply[: len(expect)]) == expect:
                return reply
            # A reply to something else. Keep waiting for ours.
