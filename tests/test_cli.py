"""CLI behaviour with the transport stubbed out."""

import pytest

from hidcam import cli, profiles, protocol, transport

PROFILE = profiles.load("econ-see3cam-24cug")
DEVICE = transport.Device("/dev/fake", "fake camera", 0x2560, 0xC128)


@pytest.fixture
def wired(monkeypatch):
    monkeypatch.setattr(cli, "_profile_and_device", lambda args: (PROFILE, DEVICE))


def _reply(payload=b"\x01\x00\x00\x00", status=1):
    return protocol.Reply(PROFILE.control, 0x00, payload, status)


def test_parser_accepts_the_new_commands():
    parser = cli.build_parser()
    for argv in (["test"], ["dump"], ["apply", "x.json"], ["list"]):
        assert parser.parse_args(argv).command == argv[0]


def test_test_command_reports_ok(monkeypatch, wired, capsys):
    monkeypatch.setattr(cli, "_transact", lambda *a, **k: _reply())
    assert cli.cmd_test(cli.build_parser().parse_args(["test"])) == 0
    assert "OK:" in capsys.readouterr().out


def test_test_command_fails_on_a_timeout(monkeypatch, wired, capsys):
    def boom(*a, **k):
        raise TimeoutError("no answer")

    monkeypatch.setattr(cli, "_transact", boom)
    assert cli.cmd_test(cli.build_parser().parse_args(["test"])) == 1
    assert "FAIL" in capsys.readouterr().out


def test_dump_emits_raw_payloads(monkeypatch, wired, capsys):
    monkeypatch.setattr(cli, "_transact", lambda *a, **k: _reply(b"\x60\x00\x00\x00"))
    assert cli.cmd_dump(cli.build_parser().parse_args(["dump"])) == 0

    import json

    document = json.loads(capsys.readouterr().out)
    assert document["settings"]["q_factor"] == {"raw": "60000000", "value": "96"}


def test_apply_skips_values_that_already_match(monkeypatch, wired, capsys, tmp_path):
    snapshot = tmp_path / "snap.json"
    snapshot.write_text('{"settings": {"q_factor": {"raw": "60000000"}}}')

    monkeypatch.setattr(cli, "_transact", lambda *a, **k: _reply(b"\x60\x00\x00\x00"))
    args = cli.build_parser().parse_args(["apply", str(snapshot)])
    assert cli.cmd_apply(args) == 0
    assert "nothing to write" in capsys.readouterr().out


def test_apply_writes_only_what_differs(monkeypatch, wired, capsys, tmp_path):
    snapshot = tmp_path / "snap.json"
    snapshot.write_text('{"settings": {"q_factor": {"raw": "60000000"}}}')

    calls = []

    def fake(args, profile, device, command, payload, timeout=None):
        calls.append((command, payload))
        # Reads report the current value 90, writes succeed.
        if command == PROFILE.feature("q_factor").get_cmd:
            return _reply(b"\x5a\x00\x00\x00")
        return _reply(b"\x01\x00\x00\x00")

    monkeypatch.setattr(cli, "_transact", fake)
    args = cli.build_parser().parse_args(["apply", str(snapshot), "--yes"])
    assert cli.cmd_apply(args) == 0

    writes = [c for c in calls if c[0] == PROFILE.feature("q_factor").set_cmd]
    assert writes == [(PROFILE.feature("q_factor").set_cmd, b"\x60\x00\x00\x00")]
