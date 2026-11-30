"""Wire format tests. No hardware needed."""

import pytest

from hidcam.protocol import (
    REPORT_LENGTH,
    ProtocolError,
    decode,
    encode,
    read_firmware,
)

CONTROL = 0xA8


def test_report_is_65_bytes():
    assert len(encode(CONTROL, 0x1B)) == REPORT_LENGTH


def test_payload_starts_after_the_report_id():
    report = encode(CONTROL, 0x1C, b"\x01\x00")
    assert report[0] == 0x00  # report id
    assert report[1] == CONTROL
    assert report[2] == 0x1C
    assert report[3:5] == b"\x01\x00"


def test_payload_is_padded_with_zeroes():
    report = encode(CONTROL, 0x1C, b"\x01")
    assert report[4:] == bytes(REPORT_LENGTH - 4)


def test_payload_may_not_exceed_four_bytes():
    with pytest.raises(ProtocolError):
        encode(CONTROL, 0x1C, b"\x00\x00\x00\x00\x00")


def _reply(control=CONTROL, command=0x1B, payload=b"\x01\x00\x00\x00", status=1):
    report = bytearray(REPORT_LENGTH)
    report[0] = control
    report[1] = command
    report[2 : 2 + len(payload)] = payload
    report[6] = status
    return bytes(report)


def test_decode_reads_payload_and_status():
    reply = decode(_reply(payload=b"\x01\x00\x00\x00", status=1), CONTROL, 0x1B)
    assert reply.ok
    assert reply.payload == b"\x01\x00\x00\x00"


def test_decode_flags_failure():
    reply = decode(_reply(status=0), CONTROL, 0x1B)
    assert not reply.ok


def test_decode_rejects_a_reply_to_another_command():
    with pytest.raises(ProtocolError, match="command"):
        decode(_reply(command=0x1C), CONTROL, 0x1B)


def test_decode_rejects_a_reply_from_another_control():
    with pytest.raises(ProtocolError, match="control"):
        decode(_reply(control=0x40), CONTROL, 0x1B)


def test_decode_rejects_a_short_report():
    with pytest.raises(ProtocolError, match="short"):
        decode(b"\xa8\x1b", CONTROL, 0x1B)


class FakeChannel:
    """Stands in for transport.Channel."""

    def __init__(self, reply: bytes) -> None:
        self.reply = reply
        self.sent = None

    def transact(self, report: bytes, expect=None) -> bytes:
        self.sent = report
        return self.reply


def test_read_firmware_decodes_the_version():
    report = bytearray(REPORT_LENGTH)
    report[0] = 0x40
    report[1] = 1
    report[2] = 2
    report[3:5] = (0x0003).to_bytes(2, "big")
    report[5:7] = (0x0004).to_bytes(2, "big")

    channel = FakeChannel(bytes(report))
    assert read_firmware(channel) == "1.2.3.4"
    assert channel.sent[1] == 0x40
