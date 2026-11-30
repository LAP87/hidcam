"""Profile parsing and feature encoding. No hardware needed."""

import pytest

from hidcam import profiles


@pytest.fixture(scope="module")
def profile():
    return profiles.load("econ-see3cam-24cug")


def test_profile_identifies_the_camera(profile):
    assert (profile.vendor, profile.product) == (0x2560, 0xC128)
    assert profile.control == 0xA8


def test_every_feature_has_a_command(profile):
    for name, feature in profile.features.items():
        assert feature.get_cmd is not None or feature.set_cmd is not None, name


def test_enum_accepts_a_name(profile):
    feature = profile.feature("stream_mode")
    assert feature.encode({"mode": "trigger", "auto_lock": 0}) == b"\x01\x00"


def test_enum_accepts_a_number(profile):
    feature = profile.feature("stream_mode")
    assert feature.encode({"mode": 0, "auto_lock": 0}) == b"\x00\x00"


def test_enum_rejects_an_unknown_name(profile):
    feature = profile.feature("flip")
    with pytest.raises(profiles.ProfileError, match="not a number or one of"):
        feature.encode("sideways")


def test_u8_round_trip(profile):
    feature = profile.feature("frame_rate")
    assert feature.encode("60") == b"\x3c"
    assert feature.decode(b"\x3c\x00\x00\x00") == "60"


def test_u32_is_big_endian(profile):
    feature = profile.feature("exposure_compensation")
    assert feature.encode(0x01020304) == b"\x01\x02\x03\x04"
    assert feature.decode(b"\x01\x02\x03\x04") == "16909060"


def test_u32_respects_the_bounds(profile):
    feature = profile.feature("exposure_compensation")
    with pytest.raises(profiles.ProfileError, match="below the minimum"):
        feature.encode(1)


def test_struct_pads_missing_fields_with_defaults(profile):
    feature = profile.feature("exposure_roi")
    assert feature.encode({"mode": "full"}) == b"\x01\x00\x00\x00"


def test_struct_decodes_names(profile):
    feature = profile.feature("flip")
    assert "horizontal" in feature.decode(b"\x01")


def test_reset_carries_no_payload(profile):
    assert profile.feature("reset").encode(None) == b""


def test_unknown_feature_is_reported(profile):
    with pytest.raises(profiles.ProfileError, match="no feature"):
        profile.feature("nonsense")
