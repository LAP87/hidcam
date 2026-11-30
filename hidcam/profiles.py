"""Device profiles: the per-model knowledge, kept out of the code."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

PROFILE_DIRS = (
    Path(__file__).resolve().parent / "profiles",
    Path.home() / ".config" / "hidcam" / "profiles",
)

NUMERIC_KINDS = {"u8": 1, "u16": 2, "u24": 3, "u32": 4}


class ProfileError(Exception):
    """The profile is missing or malformed."""


def _as_int(value, where: str) -> int:
    """TOML gives us ints, but hex constants are written as strings."""
    if isinstance(value, bool):
        raise ProfileError(f"{where}: expected a number, got a boolean")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value, 0)
        except ValueError as exc:
            raise ProfileError(f"{where}: {value!r} is not a number") from exc
    raise ProfileError(f"{where}: expected a number, got {type(value).__name__}")


@dataclass(frozen=True)
class Field:
    name: str
    width: int = 1
    values: dict[str, int] = field(default_factory=dict)
    default: int = 0


@dataclass(frozen=True)
class Feature:
    name: str
    kind: str
    get_cmd: int | None = None
    set_cmd: int | None = None
    values: dict[str, int] = field(default_factory=dict)
    fields: tuple[Field, ...] = ()
    minimum: int | None = None
    maximum: int | None = None
    help: str = ""

    # -- encoding ---------------------------------------------------------

    def encode(self, value) -> bytes:
        """Turn a user-supplied value into payload bytes."""
        if self.kind == "none":
            return b""

        if self.kind in NUMERIC_KINDS:
            number = self._number(value)
            return number.to_bytes(NUMERIC_KINDS[self.kind], "big")

        if self.kind == "enum":
            return bytes([self._named(value, self.values, self.name)])

        if self.kind == "struct":
            return b"".join(
                self._named(value.get(f.name, f.default), f.values, f"{self.name}.{f.name}")
                .to_bytes(f.width, "big")
                for f in self.fields
            )

        raise ProfileError(f"{self.name}: unknown kind {self.kind!r}")

    def decode(self, payload: bytes) -> str:
        """Turn payload bytes into something worth printing."""
        if self.kind == "none":
            return "-"

        if self.kind in NUMERIC_KINDS:
            width = NUMERIC_KINDS[self.kind]
            return str(int.from_bytes(payload[:width], "big"))

        if self.kind == "enum":
            return self._label(payload[0], self.values)

        if self.kind == "struct":
            parts, offset = [], 0
            for f in self.fields:
                raw = int.from_bytes(payload[offset : offset + f.width], "big")
                parts.append(f"{f.name}={self._label(raw, f.values)}")
                offset += f.width
            return " ".join(parts)

        raise ProfileError(f"{self.name}: unknown kind {self.kind!r}")

    # -- helpers ----------------------------------------------------------

    def _number(self, value) -> int:
        if isinstance(value, int) and not isinstance(value, bool):
            number = value
        elif isinstance(value, str):
            try:
                number = int(value, 0)
            except ValueError as exc:
                raise ProfileError(f"{self.name}: {value!r} is not a number") from exc
        else:
            raise ProfileError(f"{self.name}: expected a number")

        if self.minimum is not None and number < self.minimum:
            raise ProfileError(f"{self.name}: {number} is below the minimum {self.minimum}")
        if self.maximum is not None and number > self.maximum:
            raise ProfileError(f"{self.name}: {number} is above the maximum {self.maximum}")
        return number

    @staticmethod
    def _named(value, table: dict[str, int], where: str) -> int:
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        if isinstance(value, str):
            if value in table:
                return table[value]
            try:
                return int(value, 0)
            except ValueError as exc:
                choices = ", ".join(sorted(table)) or "none"
                raise ProfileError(
                    f"{where}: {value!r} is not a number or one of: {choices}"
                ) from exc
        raise ProfileError(f"{where}: expected a name or a number")

    @staticmethod
    def _label(raw: int, table: dict[str, int]) -> str:
        for name, number in table.items():
            if number == raw:
                return f"{name}({raw})"
        return str(raw)


@dataclass(frozen=True)
class Profile:
    path: Path
    name: str
    vendor: int
    product: int
    control: int
    report_length: int
    features: dict[str, Feature]

    @classmethod
    def load(cls, path: Path) -> "Profile":
        try:
            data = tomllib.loads(path.read_text())
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ProfileError(f"{path}: {exc}") from exc

        device = data.get("device")
        if not device:
            raise ProfileError(f"{path}: missing [device] table")

        features = {}
        for name, spec in data.get("features", {}).items():
            where = f"{path}: features.{name}"
            fields = tuple(
                Field(
                    name=f["name"],
                    width=_as_int(f.get("width", 1), where),
                    values={k: _as_int(v, where) for k, v in f.get("values", {}).items()},
                    default=_as_int(f.get("default", 0), where),
                )
                for f in spec.get("fields", [])
            )
            features[name] = Feature(
                name=name,
                kind=spec.get("kind", "u8"),
                get_cmd=_as_int(spec["get"], where) if "get" in spec else None,
                set_cmd=_as_int(spec["set"], where) if "set" in spec else None,
                values={k: _as_int(v, where) for k, v in spec.get("values", {}).items()},
                fields=fields,
                minimum=_as_int(spec["min"], where) if "min" in spec else None,
                maximum=_as_int(spec["max"], where) if "max" in spec else None,
                help=spec.get("help", ""),
            )

        return cls(
            path=path,
            name=device.get("name", path.stem),
            vendor=_as_int(device["vid"], str(path)),
            product=_as_int(device["pid"], str(path)),
            control=_as_int(device.get("control", 0xA8), str(path)),
            report_length=_as_int(device.get("report_length", 65), str(path)),
            features=features,
        )

    def feature(self, name: str) -> Feature:
        try:
            return self.features[name]
        except KeyError:
            choices = ", ".join(sorted(self.features))
            raise ProfileError(f"{self.name} has no feature {name!r}. Known: {choices}") from None


def available() -> list[Path]:
    """Every profile file we can see."""
    found = []
    for directory in PROFILE_DIRS:
        if directory.is_dir():
            found.extend(sorted(directory.glob("*.toml")))
    return found


def load_all() -> list[Profile]:
    profiles = []
    for path in available():
        try:
            profiles.append(Profile.load(path))
        except ProfileError:
            continue
    return profiles


def find_for(vendor: int, product: int) -> Profile | None:
    for profile in load_all():
        if profile.vendor == vendor and profile.product == product:
            return profile
    return None


def load(name: str) -> Profile:
    """Load a profile by name (without .toml) or by path."""
    candidate = Path(name).expanduser()
    if candidate.is_file():
        return Profile.load(candidate)

    for directory in PROFILE_DIRS:
        path = directory / f"{name}.toml"
        if path.is_file():
            return Profile.load(path)

    known = ", ".join(p.stem for p in available()) or "none"
    raise ProfileError(f"no profile named {name!r}. Available: {known}")
