# hidcam

Control the camera settings that Linux never exposes.

Standard UVC gives you brightness, gain, white balance and a handful of other
controls. Many industrial cameras keep the *interesting* ones — trigger mode,
strobe output, burst length, exposure ROI — in a vendor-specific **HID channel**
that the kernel's `uvcvideo` driver never touches. There is no `v4l2-ctl` flag
for them, nothing in `/sys`, and nothing in any GUI.

`hidcam` talks to that channel directly, from userspace, without a vendor SDK.

## What V4L2 already gives you

Measured on an e-con See3CAM_24CUG: of the 13 settings in its HID channel,
**11 are unreachable from V4L2**. Only frame rate and flicker avoidance have
UVC equivalents.

| Setting | V4L2 |
|---|---|
| frame rate | yes (`VIDIOC_S_PARM`) |
| flicker avoidance | yes (`power_line_frequency`) |
| **stream mode (trigger)** | **no** |
| **strobe** | **no** |
| **burst length** | **no** |
| **exposure ROI** | **no** |
| **denoise** | **no** |
| **JPEG quality** | **no** |
| **flip / mirror** | **no** |
| **exposure compensation** | **no** |
| **special effects** | **no** |
| **face detection** | **no** |
| **smile detection** | **no** |

`hidcam` complements `qv4l2` and `v4l2-ctl`; it does not replace them.

## Install

```bash
git clone https://github.com/<you>/hidcam.git
cd hidcam
pip install --user .
```

Python 3.11 or newer. No dependencies outside the standard library.

### Let your user talk to the camera

`/dev/hidraw*` is `root:root 0600` by default. Install the udev rule:

```bash
sudo cp udev/99-hidcam.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules && sudo udevadm trigger
```

Unplug and replug the camera, then check with `hidcam list`.

## Usage

```bash
hidcam list                     # hidraw devices, and which have a profile
hidcam info                     # device, profile, firmware version
hidcam features                 # every control in the profile
hidcam get stream_mode          # -> mode=master(0) auto_lock=0
hidcam set stream_mode trigger
hidcam set strobe strobe
hidcam set frame_rate 60
hidcam set exposure_roi full
hidcam set flip horizontal
hidcam reset                    # factory defaults
hidcam test                     # read every control, report health
hidcam dump > camera.json       # snapshot every value
hidcam apply camera.json        # restore, writing only what differs
```

Struct features take `--field name=value`:

```bash
hidcam set exposure_roi --field mode=manual --field x=0 --field y=0 --field window=0
hidcam set face_detect --field enable=on --field overlay=on
```

Anything else, raw:

```bash
hidcam raw --cmd 0x1b                    # read
hidcam raw --cmd 0x1c --value 0x01       # write
hidcam raw --cmd 0x0e --bytes 01,00,01   # explicit payload
```

Add `--json` for machine-readable output, `--device /dev/hidrawN` to pick a
node, `--profile NAME` to force a profile.

### Health check

`hidcam test` reads every readable control and prints the round-trip time for
each one. It answers the question you actually ask when a camera misbehaves:
*does it answer at all?*

```
$ hidcam test
e-con See3CAM_24CUG at /dev/hidraw14
  special_effect         normal(1)  (51 ms)
  ...
  stream_mode            mode=master(0) auto_lock=0  (51 ms)

OK: 13 controls answered in 1796 ms (slowest 1184 ms)
```

Exit status is 1 if anything timed out or was rejected, so it drops straight
into a CI step or a boot script.

### Snapshots

`hidcam dump` writes every value to JSON, including the raw payload, so it
round-trips exactly:

```bash
hidcam dump > rig-a.json
hidcam apply rig-a.json --dry-run    # show what would change
hidcam apply rig-a.json              # write only the values that differ
```

Useful when several cameras must be configured identically, or when you want a
known-good state to return to after experimenting.

## How it works

The device accepts 65-byte HID reports on `/dev/hidrawN`. The request and the
reply are shifted one byte relative to each other:

```
request   [0]=report id  [1]=control  [2]=command  [3..6]=payload
reply     [0]=control    [1]=command  [2..5]=payload  [6]=status
```

No ioctls, no driver, no root once the udev rule is in place.

## Supported devices

| Device | Status |
|---|---|
| e-con See3CAM_24CUG | all 13 settings, verified on hardware (firmware 1.9.387.8) |

A device is supported when there is a profile for it in `hidcam/profiles/`. Adding one
is usually a matter of copying the vendor's command constants into a TOML file —
see `hidcam/profiles/econ-see3cam-24cug.toml` for the shape.

## Adding a profile

```toml
[device]
name = "Vendor Model"
vid  = 0x1234
pid  = 0x5678
control = 0xa8

[features.stream_mode]
get = 0x1b
set = 0x1c
kind = "enum"

[features.stream_mode.values]
master  = 0x00
trigger = 0x01
```

`kind` is one of `u8`, `u16`, `u24`, `u32`, `enum`, `struct` or `none`.
Struct features declare `[[features.<name>.fields]]` with a `name` and
optionally `values`, `width` and `default`.

Test it with `hidcam features`, then `hidcam get` before `hidcam set` — reads
are always safe, writes are not.

## Troubleshooting

**`Permission denied` on `/dev/hidrawN`.** The udev rule is not in effect. On
some systems systemd-logind does not apply the `uaccess` ACL to hidraw nodes
even though the tag is set — verify with `getfacl /dev/hidrawN`. The shipped
rule therefore also sets `MODE="0660", GROUP="video"`. Make sure your user is
in that group, then reload:

```bash
sudo cp udev/99-hidcam.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger --action=change --subsystem-match=hidraw
```

**`no hidraw device with ID ...`.** Run `hidcam list` and `lsusb`. Some cameras
only enumerate on a real USB 3 SuperSpeed port — a USB 2 port or hub gives
total silence, with nothing at all in `dmesg`.

**`did not answer within 5s`.** Something else is holding the node, or the
camera is in a bad state. Replug it.

**The first command after streaming stops is dropped.** Measured on a
See3CAM_24CUG: right after `v4l2-ctl` or OpenCV releases the video node, roughly
eight out of ten HID commands are swallowed — the write is accepted but no
reply ever arrives, even with a 20 s timeout. An immediate retry answers in
about 100 ms. `hidcam` therefore retries by default (`--retries`, default 2)
and caps the first attempt at 2 s, so a dropped command costs about 2 s
instead of the full timeout. Found by running a camera for seven hours.

On the e-con See3CAM_24CUG the status LED follows the streaming state, not
health: **red** when idle, **yellow/orange** while streaming. A camera that has
hung in trigger mode also shows yellow, so the LED cannot tell a working camera
from a stuck one — but red means nothing is streaming.

## Trigger mode

Verified on hardware. `hidcam set stream_mode --field mode=trigger` stops the
stream completely: the camera waits for a trigger and delivers nothing, so
`v4l2-ctl` and OpenCV simply block. Setting `mode=master` resumes immediately,
with no replug needed.

Two things worth knowing:

- The camera **does not acknowledge** the write when it enters trigger mode.
  The value lands anyway, so `hidcam` falls back to reading it back and says so.
- This model has **no software trigger command** in its HID map, and Linux does
  not implement UVC's still-image trigger. Trigger mode is only useful if
  something is wired to the camera's trigger input.

If you leave a camera in trigger mode and it stops answering HID entirely,
unplug and replug it. The status LED will not help: it is yellow both while
streaming normally and while hung, because it tracks the streaming state rather
than health.

## Safety

Reading is safe. **Writing an unknown command can leave a camera unresponsive**
until it is unplugged. That is why `get` exists, why profiles are explicit, and
why there is no firmware update path in this tool.

`hidcam reset` restores factory defaults and will discard your settings.

## NOTICE

The protocol constants in `hidcam/profiles/` are derived from e-con Systems' QtCAM,
which is licensed under GPL-3.0:

> https://github.com/econsysqtcam/qtcam — `src/see3cam_24cug.h`

This project is therefore also GPL-3.0. It is an independent implementation;
no code from QtCAM is copied, only the wire protocol. e-con Systems is not
affiliated with this project and does not endorse it. "See3CAM" is a trademark
of e-con Systems, used here only to identify the hardware.

## License

GPL-3.0-only. See `LICENSE`.
