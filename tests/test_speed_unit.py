"""Speed unit handling (K06): SpeedUnitDetector + Companion detection."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

from custom_components.entity_distance.coordinator import EntityDistanceCoordinator
from custom_components.entity_distance.models import SpeedUnitDetector

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
STEP_DEG = 0.0027  # ~300 m north per fix
STEP_S = 60  # -> ~5 m/s


def _drive(det, raw_speed, n=9, acc=10.0):
    for i in range(n):
        det.observe(50.0 + i * STEP_DEG, 8.0, acc, T0 + timedelta(seconds=i * STEP_S), raw_speed)


def test_detects_ms():
    det = SpeedUnitDetector()
    _drive(det, 5.0)  # implied ~5 m/s == reported -> m/s
    assert det.factor == 3.6


def test_detects_kmh():
    det = SpeedUnitDetector()
    _drive(det, 18.0)  # implied 5 m/s, reported 18 -> km/h
    assert det.factor == 1.0


def test_ambiguous_stays_unknown():
    det = SpeedUnitDetector()
    _drive(det, 11.0)  # ratio ~0.45 (mph/knots) -> not guessed
    assert det.factor is None


def test_needs_min_samples():
    det = SpeedUnitDetector()
    _drive(det, 5.0, n=5)
    assert det.factor is None


def test_repeated_position_ignored():
    det = SpeedUnitDetector()
    det.observe(50.0, 8.0, 10.0, T0, 5.0)
    det.observe(50.0, 8.0, 10.0, T0 + timedelta(seconds=60), 5.0)
    assert det.ratios == [] and det.prev_time == T0


def test_bad_samples_rejected():
    det = SpeedUnitDetector()
    det.observe(50.0, 8.0, 10.0, T0, 5.0)
    det.observe(50.0 + STEP_DEG, 8.0, 10.0, T0 + timedelta(seconds=60), 0.0)  # stationary reading
    det.observe(50.0 + 2 * STEP_DEG, 8.0, 150.0, T0 + timedelta(seconds=120), 5.0)  # poor GPS
    det.observe(50.0 + 3 * STEP_DEG, 8.0, 10.0, T0 + timedelta(seconds=125), 5.0)  # dt < 30 s
    det.observe(50.0 + 2.0001 * STEP_DEG, 8.0, 10.0, T0 + timedelta(seconds=200), 5.0)  # < 200 m
    det.observe(50.0 + 5 * STEP_DEG, 8.0, 10.0, T0 + timedelta(seconds=2000), 5.0)  # dt > 900 s
    det.observe(50.0 + 6 * STEP_DEG, 8.0, 10.0, T0 + timedelta(seconds=2060), None)  # no speed
    assert det.ratios == []


def test_ratio_window_capped():
    det = SpeedUnitDetector()
    _drive(det, 5.0, n=45)
    assert len(det.ratios) == SpeedUnitDetector.MAX_SAMPLES


def _coord(platform=None, raises=False):
    c = MagicMock()
    reg = MagicMock()
    reg.async_get.return_value = None if platform is None else MagicMock(platform=platform)
    with patch(
        "custom_components.entity_distance.coordinator.er.async_get",
        side_effect=RuntimeError if raises else None,
        return_value=reg,
    ):
        return EntityDistanceCoordinator._is_companion(c, "device_tracker.x")


def test_is_companion_true_for_mobile_app():
    assert _coord("mobile_app") is True


def test_is_companion_false_for_other_platform():
    assert _coord("gpslogger") is False


def test_is_companion_false_when_not_in_registry():
    assert _coord(None) is False


def test_is_companion_false_when_registry_unavailable():
    assert _coord(raises=True) is False


def test_fast_reporting_tracker_learns():
    """n=1: fixes every 10 s / 29 s keep the anchor until >= 30 s have passed."""
    for step_s, lat_step in ((10, 0.0018), (29, 0.0052)):  # ~20 m/s northbound
        det = SpeedUnitDetector()
        for i in range(400):
            det.observe(50.0 + i * lat_step, 8.0, 10.0, T0 + timedelta(seconds=i * step_s), 20.0)
        assert det.factor == 3.6, step_s
