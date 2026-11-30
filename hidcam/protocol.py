"""Wire format for vendor HID control channels on UVC cameras.

The camera accepts 65-byte HID reports. The first byte of an outgoing report
is the HID report ID (always 0 here), so the payload starts at offset 1.
Replies come back with the payload at offset 0 -- the request and the reply
are shifted one byte relative to each other::

    request   [0]=report id   [1]=control  [2]=command  [3..6]=payload
    reply     [0]=control     [1]=command  [2..5]=payload  [6]=status

This asymmetry is not a bug in the driver: it is what the device does.
"""

from __future__ import annotations

from dataclasses import dataclass

REPORT_LENGTH = 65
PAYLOAD_MAX = 4

STATUS_FAIL = 0x00
STATUS_OK = 0x01


class ProtocolError(Exception):
    """The device answered, but not in a way we understand."""


def encode(control: int, command: int, payload: bytes = b"") -> bytes:
    """Build an outgoing report."""
    if len(payload) > PAYLOAD_MAX:
        raise ProtocolError(
            f"payload is {len(payload)} bytes, the protocol allows {PAYLOAD_MAX}"
        )
    report = bytearray(REPORT_LENGTH)
    report[1] = control
    report[2] = command
    report[3 : 3 + len(payload)] = payload
    return bytes(report)


@dataclass(frozen=True)
class Reply:
    """A decoded reply."""

    control: int
    command: int
    payload: bytes
    status: int

    @property
    def ok(self) -> bool:
        return self.status == STATUS_OK


def decode(report: bytes, control: int, command: int) -> Reply:
    """Decode a reply and verify that it belongs to the request we sent."""
    if len(report) < 7:
        raise ProtocolError(f"short reply: only {len(report)} bytes")

    if report[0] != control:
        raise ProtocolError(
            f"reply control is 0x{report[0]:02x}, expected 0x{control:02x}"
        )
    if report[1] != command:
        raise ProtocolError(
            f"reply command is 0x{report[1]:02x}, expected 0x{command:02x}"
        )

    return Reply(report[0], report[1], bytes(report[2:6]), report[6])


def read_firmware(channel, timeout: float = 5.0) -> str:
    """Read the firmware version.

    This is a top-level command: the control byte carries the request itself
    and there is no sub-command. The reply layout is

        [0]=0x40  [1]=major  [2]=minor  [3..4]=sdk  [5..6]=svn
    """
    command = 0x40
    reply = channel.transact(encode(command, 0x00), expect=(command,))

    if reply[0] != command:
        raise ProtocolError(f"firmware reply starts with 0x{reply[0]:02x}, expected 0x40")

    major, minor = reply[1], reply[2]
    sdk = (reply[3] << 8) | reply[4]
    svn = (reply[5] << 8) | reply[6]
    return f"{major}.{minor}.{sdk}.{svn}"
