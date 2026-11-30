"""Control camera settings that live in a vendor HID channel.

Standard UVC exposes a fixed set of controls. Many industrial cameras keep
the interesting ones -- trigger mode, strobe, ROI, burst length -- in a
vendor-specific HID channel that the Linux kernel never touches. hidcam
talks to that channel directly.
"""

__version__ = "0.1.0"

from .protocol import ProtocolError, Reply, decode, encode
from .transport import Channel, Device, DeviceBusy, DeviceNotFound, find, scan

__all__ = [
    "Channel",
    "Device",
    "DeviceBusy",
    "DeviceNotFound",
    "ProtocolError",
    "Reply",
    "decode",
    "encode",
    "find",
    "scan",
    "__version__",
]
