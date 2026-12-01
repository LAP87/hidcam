"""Command line interface."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import profiles, protocol, transport

RESET_FEATURE = "reset"
FIRST_ATTEMPT_TIMEOUT = 2.0


def _fail(message: str) -> "NoReturn":  # type: ignore[name-defined]
    print(f"hidcam: {message}", file=sys.stderr)
    raise SystemExit(1)


def _profile_and_device(args) -> tuple[profiles.Profile, transport.Device]:
    """Work out which profile applies and which node to talk to."""
    if args.profile:
        profile = profiles.load(args.profile)
    else:
        device = _device_from_args(args)
        profile = profiles.find_for(device.vendor, device.product)
        if profile is None:
            _fail(
                f"no profile for {device.vendor:04x}:{device.product:04x} "
                f"({device.name}). Add one to profiles/, or pass --profile."
            )
        return profile, device

    device = _device_from_args(args, profile)
    return profile, device


def _device_from_args(args, profile: profiles.Profile | None = None) -> transport.Device:
    if args.device:
        for device in transport.scan():
            if device.path == args.device:
                return device
        _fail(f"{args.device} is not a hidraw device on this system")

    if profile is None:
        # No profile and no --device: only makes sense if exactly one camera
        # with a known profile is plugged in.
        known = profiles.load_all()
        candidates = [
            d for d in transport.scan() if any(
                d.vendor == p.vendor and d.product == p.product for p in known
            )
        ]
        if len(candidates) != 1:
            _fail(
                "cannot tell which camera to use. Pass --device /dev/hidrawN "
                "or --profile NAME."
            )
        return candidates[0]

    return transport.find(profile.vendor, profile.product)


# -- commands --------------------------------------------------------------


def cmd_list(args) -> int:
    devices = transport.scan()
    if not devices:
        print("No hidraw devices found.")
        return 0

    for device in devices:
        profile = profiles.find_for(device.vendor, device.product)
        marker = f"  [{profile.name}]" if profile else ""
        print(f"{device.path}  {device.ids}  {device.name}{marker}")
    return 0


def cmd_features(args) -> int:
    profile, _ = _profile_and_device(args)

    if args.json:
        print(json.dumps(
            {
                name: {
                    "kind": f.kind,
                    "get": f.get_cmd,
                    "set": f.set_cmd,
                    "values": f.values,
                    "help": f.help,
                }
                for name, f in profile.features.items()
            },
            indent=2,
        ))
        return 0

    print(f"{profile.name} ({profile.vendor:04x}:{profile.product:04x})")
    width = max(len(n) for n in profile.features)
    for name, feature in profile.features.items():
        commands = []
        if feature.get_cmd is not None:
            commands.append(f"get=0x{feature.get_cmd:02x}")
        if feature.set_cmd is not None:
            commands.append(f"set=0x{feature.set_cmd:02x}")
        values = ""
        if feature.values:
            values = "  [" + " | ".join(sorted(feature.values)) + "]"
        print(f"  {name:<{width}}  {' '.join(commands):<18}{values}")
        if feature.help:
            print(f"  {'':<{width}}  {feature.help}")
    return 0


def cmd_info(args) -> int:
    profile, device = _profile_and_device(args)

    with transport.Channel(device.path, args.timeout) as channel:
        firmware = protocol.read_firmware(channel, args.timeout)

    if args.json:
        print(json.dumps(
            {
                "device": device.path,
                "name": device.name,
                "ids": device.ids,
                "profile": profile.name,
                "control": f"0x{profile.control:02x}",
                "firmware": firmware,
            },
            indent=2,
        ))
        return 0

    print(f"device    {device.path}")
    print(f"name      {device.name}")
    print(f"ids       {device.ids}")
    print(f"profile   {profile.name}")
    print(f"control   0x{profile.control:02x}")
    print(f"firmware  {firmware}")
    return 0


def _transact(args, profile, device, command: int, payload: bytes, timeout: float | None = None):
    """Send one command, retrying when the camera drops it.

    The first HID command after a stream stops is frequently swallowed: the
    write is accepted but no reply ever comes, and an immediate retry answers
    in about 100 ms. Measured on a See3CAM_24CUG, 8 of 10 first attempts after
    a stream were lost and all of them succeeded on the second try.
    """
    attempts = max(1, getattr(args, "retries", 0) + 1)
    wait = args.timeout if timeout is None else timeout
    last_error: TimeoutError | None = None

    for attempt in range(attempts):
        # A working camera answers in about 100 ms. Waiting the full timeout on
        # the first attempt only makes a dropped command feel slow.
        attempt_wait = min(wait, FIRST_ATTEMPT_TIMEOUT) if attempt == 0 else wait
        try:
            with transport.Channel(device.path, attempt_wait) as channel:
                raw = channel.transact(
                    protocol.encode(profile.control, command, payload),
                    expect=(profile.control, command),
                )
            return protocol.decode(raw, profile.control, command)
        except TimeoutError as exc:
            last_error = exc

    raise last_error  # type: ignore[misc]


def cmd_get(args) -> int:
    profile, device = _profile_and_device(args)
    feature = profile.feature(args.feature)

    if feature.get_cmd is None:
        _fail(f"{args.feature} is write-only")

    reply = _transact(args, profile, device, feature.get_cmd, b"")
    if not reply.ok:
        _fail(f"{args.feature}: the camera rejected the read (status 0x{reply.status:02x})")

    value = feature.decode(reply.payload)
    if args.json:
        print(json.dumps({"feature": args.feature, "value": value}, indent=2))
    else:
        print(value)
    return 0


def cmd_set(args) -> int:
    profile, device = _profile_and_device(args)
    feature = profile.feature(args.feature)

    if feature.set_cmd is None:
        _fail(f"{args.feature} is read-only")

    payload = feature.encode(_struct_value(args, feature))

    try:
        reply = _transact(args, profile, device, feature.set_cmd, payload)
    except TimeoutError:
        # Changing the streaming state makes some cameras drop the reply to the
        # write. The write still lands, so confirm it with a read instead of
        # reporting a failure.
        reply = None

    if reply is None:
        if feature.get_cmd is None:
            _fail(f"{args.feature}: the camera did not acknowledge the write")
        check = _transact(args, profile, device, feature.get_cmd, b"")
        if check.ok and check.payload[: len(payload)] == payload:
            if not args.quiet:
                print(
                    f"{args.feature} = {feature.decode(check.payload)}"
                    "  (read back; the camera did not acknowledge)"
                )
            return 0
        _fail(
            f"{args.feature}: no acknowledgement and the value did not stick"
        )

    if not reply.ok:
        _fail(f"{args.feature}: the camera rejected the value (status 0x{reply.status:02x})")

    if not args.quiet:
        print(f"{args.feature} = {feature.decode(reply.payload)}")
    return 0


def _struct_value(args, feature: profiles.Feature):
    """Collect a struct feature from --field name=value pairs."""
    if feature.kind != "struct":
        if args.value is None:
            _fail(f"{feature.name} needs a value")
        return args.value

    values = {f.name: f.default for f in feature.fields}
    if args.value is not None:
        values[feature.fields[0].name] = args.value

    for item in args.field:
        name, sep, value = item.partition("=")
        if not sep:
            _fail(f"--field expects name=value, got {item!r}")
        if name not in values:
            known = ", ".join(values)
            _fail(f"unknown field {name!r} for {feature.name}. Fields: {known}")
        values[name] = value

    return values


def cmd_reset(args) -> int:
    profile, device = _profile_and_device(args)
    feature = profile.feature(RESET_FEATURE)

    if not args.yes and sys.stdin.isatty():
        print(f"Reset {profile.name} to factory defaults? [y/N] ", end="", flush=True)
        if input().strip().lower() not in {"y", "yes"}:
            print("Aborted.")
            return 1

    reply = _transact(args, profile, device, feature.set_cmd, b"")
    if not reply.ok:
        _fail(f"reset failed (status 0x{reply.status:02x})")

    print("Camera reset to defaults.")
    return 0


def cmd_raw(args) -> int:
    profile, device = _profile_and_device(args)

    payload = bytes.fromhex(args.bytes.replace(",", "")) if args.bytes else b""
    if args.value is not None:
        payload += args.value.to_bytes(4, "big").lstrip(b"\x00")

    reply = _transact(args, profile, device, args.cmd, payload)
    print(
        f"control=0x{reply.control:02x} command=0x{reply.command:02x} "
        f"payload={reply.payload.hex()} status=0x{reply.status:02x}"
    )
    return 0 if reply.ok else 1


def cmd_test(args) -> int:
    """Read every readable control and report whether the camera answers."""
    profile, device = _profile_and_device(args)

    print(f"{profile.name} at {device.path}")
    failures = 0
    slowest = 0.0
    started = time.monotonic()

    for name, feature in profile.features.items():
        if feature.get_cmd is None:
            continue

        began = time.monotonic()
        try:
            reply = _transact(args, profile, device, feature.get_cmd, b"", timeout=min(args.timeout, 3.0))
        except TimeoutError:
            failures += 1
            print(f"  {name:<22} TIMEOUT")
            continue

        elapsed = (time.monotonic() - began) * 1000
        slowest = max(slowest, elapsed)

        if not reply.ok:
            failures += 1
            print(f"  {name:<22} REJECTED status=0x{reply.status:02x}")
        else:
            print(f"  {name:<22} {feature.decode(reply.payload)}  ({elapsed:.0f} ms)")

    total = (time.monotonic() - started) * 1000
    answered = len([f for f in profile.features.values() if f.get_cmd is not None])

    print()
    if failures:
        print(f"FAIL: {failures} of {answered} controls did not answer ({total:.0f} ms)")
        return 1

    print(f"OK: {answered} controls answered in {total:.0f} ms (slowest {slowest:.0f} ms)")
    return 0


def cmd_dump(args) -> int:
    """Snapshot every readable control as JSON, raw payload included."""
    profile, device = _profile_and_device(args)

    settings = {}
    for name, feature in profile.features.items():
        if feature.get_cmd is None:
            continue
        try:
            reply = _transact(args, profile, device, feature.get_cmd, b"")
        except TimeoutError:
            settings[name] = {"error": "timeout"}
            continue
        if not reply.ok:
            settings[name] = {"error": f"status 0x{reply.status:02x}"}
            continue
        settings[name] = {
            "raw": reply.payload.hex(),
            "value": feature.decode(reply.payload),
        }

    print(json.dumps(
        {
            "profile": profile.name,
            "device": device.ids,
            "path": device.path,
            "settings": settings,
        },
        indent=2,
    ))
    return 0


def cmd_apply(args) -> int:
    """Restore a snapshot, writing only the values that differ."""
    profile, device = _profile_and_device(args)

    try:
        document = json.loads(Path(args.file).read_text())
    except (OSError, json.JSONDecodeError) as exc:
        _fail(f"cannot read {args.file}: {exc}")

    plan = []
    for name, entry in document.get("settings", {}).items():
        if "raw" not in entry:
            continue
        try:
            feature = profile.feature(name)
        except profiles.ProfileError:
            print(f"skipping {name}: not in this profile", file=sys.stderr)
            continue
        if feature.set_cmd is None:
            continue

        payload = bytes.fromhex(entry["raw"])
        if feature.get_cmd is not None:
            try:
                current = _transact(args, profile, device, feature.get_cmd, b"")
            except TimeoutError:
                current = None
            if current is not None and current.payload[: len(payload)] == payload:
                continue

        plan.append((feature, payload))

    if not plan:
        print("Already matches the snapshot, nothing to write.")
        return 0

    for feature, payload in plan:
        print(f"  {feature.name:<22} -> {feature.decode(payload)}")

    if args.dry_run:
        print("Dry run, nothing written.")
        return 0

    if not args.yes and sys.stdin.isatty():
        print(f"Write {len(plan)} value(s)? [y/N] ", end="", flush=True)
        if input().strip().lower() not in {"y", "yes"}:
            print("Aborted.")
            return 1

    failures = 0
    for feature, payload in plan:
        try:
            reply = _transact(args, profile, device, feature.set_cmd, payload)
        except TimeoutError:
            print(f"  {feature.name:<22} no acknowledgement", file=sys.stderr)
            failures += 1
            continue
        if not reply.ok:
            print(f"  {feature.name:<22} rejected", file=sys.stderr)
            failures += 1

    if failures:
        _fail(f"{failures} value(s) were not written")
    print(f"Wrote {len(plan)} value(s).")
    return 0


# -- parser ----------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hidcam",
        description="Control the camera settings that live in a vendor HID "
        "channel instead of in standard UVC.",
    )
    parser.add_argument("--device", help="hidraw node, e.g. /dev/hidraw3")
    parser.add_argument("--profile", help="profile name or path")
    parser.add_argument(
        "--timeout", type=float, default=transport.DEFAULT_TIMEOUT,
        help="reply timeout in seconds (default: %(default)s)",
    )
    parser.add_argument(
        "--retries", type=int, default=2,
        help="retries when the camera drops a command (default: %(default)s)",
    )
    parser.add_argument("--json", action="store_true", help="machine readable output")

    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="show hidraw devices and known profiles")
    p_list.set_defaults(func=cmd_list)

    p_info = sub.add_parser("info", help="device, profile and firmware version")
    p_info.set_defaults(func=cmd_info)

    p_features = sub.add_parser("features", help="list the controls in the profile")
    p_features.set_defaults(func=cmd_features)

    p_get = sub.add_parser("get", help="read one control")
    p_get.add_argument("feature")
    p_get.set_defaults(func=cmd_get)

    p_set = sub.add_parser("set", help="write one control")
    p_set.add_argument("feature")
    p_set.add_argument("value", nargs="?", help="value, name or number")
    p_set.add_argument(
        "--field", action="append", default=[], metavar="NAME=VALUE",
        help="struct field, repeatable",
    )
    p_set.add_argument("-q", "--quiet", action="store_true")
    p_set.set_defaults(func=cmd_set)

    p_reset = sub.add_parser("reset", help="restore factory defaults")
    p_reset.add_argument("-y", "--yes", action="store_true")
    p_reset.set_defaults(func=cmd_reset)

    p_raw = sub.add_parser("raw", help="send an arbitrary command")
    p_raw.add_argument("--cmd", type=lambda v: int(v, 0), required=True)
    p_raw.add_argument("--value", type=lambda v: int(v, 0))
    p_raw.add_argument("--bytes", help="hex payload, e.g. 01,00,01")
    p_raw.set_defaults(func=cmd_raw)

    p_test = sub.add_parser("test", help="read every control and report health")
    p_test.set_defaults(func=cmd_test)

    p_dump = sub.add_parser("dump", help="snapshot every control as JSON")
    p_dump.set_defaults(func=cmd_dump)

    p_apply = sub.add_parser("apply", help="restore a snapshot")
    p_apply.add_argument("file")
    p_apply.add_argument("-y", "--yes", action="store_true")
    p_apply.add_argument("-n", "--dry-run", action="store_true")
    p_apply.set_defaults(func=cmd_apply)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        return args.func(args)
    except (
        profiles.ProfileError,
        protocol.ProtocolError,
        transport.DeviceNotFound,
        transport.DeviceBusy,
        TimeoutError,
    ) as exc:
        _fail(str(exc))
    return 1
