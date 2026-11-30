# Contributing

Bug reports and profiles for other cameras are both welcome.

## Adding a profile

The most useful contribution is a profile for a camera you own. You need:

1. The vendor's command map — usually in their SDK source, a datasheet, or
   found by sniffing their app with `usbmon` + Wireshark.
2. The USB IDs: `lsusb` gives them, e.g. `2560:c128`.
3. The control byte: the first byte of the vendor payload, `0xA8` for e-con.

Probe with `get` before you `set` anything. A wrong write can leave a camera
unresponsive until it is replugged.

## Code

- Standard library only. No dependencies.
- `tests/` must pass: `python -m pytest`.
- Keep device-specific knowledge in `hidcam/profiles/`, never in `hidcam/`.

## Licensing of contributions

By submitting a pull request you agree to license your contribution under
GPL-3.0-only, the license of this project.

Please do not copy code from a vendor's SDK. Protocol constants and the shape
of the wire format are fine to transcribe; implementation should be your own.
