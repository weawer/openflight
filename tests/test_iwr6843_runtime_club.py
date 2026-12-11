"""Runtime forwards per-shot geometry and club-path inputs."""

import math
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from openflight.iwr6843.calibration import Calibration
from openflight.iwr6843.club import ClubPathResult
from openflight.iwr6843.lcmf import LCMFResult
from openflight.iwr6843.recovery import RecoveryCandidate
from openflight.iwr6843.runtime import IWR6843Runtime
from openflight.iwr6843.tracking import BallTrack
from openflight.iwr6843.lcmf import BallRangeEvidence, LCMFResult
from openflight.iwr6843.runtime import IWR6843Runtime, camera_horizontal_input
from openflight.iwr6843.tracking import BallTrack, accepted_range_evidence


@pytest.fixture(autouse=True)
def _prepared_capture():
    """Runtime unit tests mock LCMF, so they also mock its decode boundary."""
    with patch(
        "openflight.iwr6843.runtime.prepare_lcmf_capture",
        return_value=SimpleNamespace(vertical=object()),
    ):
        yield


class FakeCapture:
    valid = True
    raw = b"x" * 32
    path = None
    error = None
    trigger_timestamp = 1.0
    dump_duration_s = 5.3
    sequence = 1
    noise_power = None


class FakeMonitor:
    def capture_for_shot(self, _ts, timeout_s):
        return FakeCapture()

    def stop(self):
        pass


def _runtime(**kwargs):
    return IWR6843Runtime(
        capture_monitor=FakeMonitor(),
        calibration=object(),
        net_range_m=4.064,
        **kwargs,
    )


def _candidate(speed_mph=100.0):
    speed_ms = speed_mph / 2.23694
    return RecoveryCandidate(
        track=BallTrack(
            speed_ms=speed_ms,
            slope_bins=100.0,
            intercept_bins=20.0,
            rms_bins=0.30,
            n_inliers=24,
            t_first=0.010,
            t_last=0.030,
            low_confidence=False,
        ),
        scope="window",
        impact_s=0.012,
        speed_ratio=speed_mph / 100.0,
    )


def test_ops_guided_estimator_leaves_speed_consistent_measurement_unchanged():
    baseline = LCMFResult(status="accepted", angle_deg=20.0, track_speed_mph=105.0)

    with (
        patch("openflight.iwr6843.runtime.estimate_lcmf_v1", return_value=baseline),
        patch("openflight.iwr6843.runtime.find_recovery_candidates") as find_candidates,
    ):
        result = _runtime().process_shot(
            impact_timestamp=1.0,
            ball_speed_mph=100.0,
            club="9i",
        )

    assert result.measurement is baseline
    find_candidates.assert_not_called()


def test_ops_guided_estimator_replaces_a_speed_mismatch_and_marks_single_channel():
    baseline = LCMFResult(status="accepted", angle_deg=10.7, track_speed_mph=130.0)
    recovered = LCMFResult(
        status="accepted_low_confidence_recovery",
        angle_deg=16.8,
        track_speed_mph=100.0,
        n_frames=6,
        single_channel=True,
    )
    candidate = _candidate()

    with (
        patch(
            "openflight.iwr6843.runtime.estimate_lcmf_v1",
            side_effect=[baseline, recovered],
        ) as estimate,
        patch(
            "openflight.iwr6843.runtime.find_recovery_candidates",
            return_value=[candidate],
        ) as find_candidates,
        patch("openflight.iwr6843.runtime.estimate_club_path", return_value=None),
    ):
        result = _runtime().process_shot(
            impact_timestamp=1.0,
            ball_speed_mph=100.0,
            club="9i",
        )

    assert result.measurement.angle_deg == pytest.approx(16.8)
    assert result.measurement.status == "accepted_ops_guided_single_channel"
    assert estimate.call_count == 2
    prepared = estimate.call_args_list[0].kwargs["prepared"]
    assert estimate.call_args_list[1].kwargs["prepared"] is prepared
    assert find_candidates.call_args.kwargs["prepared"] is prepared.vertical
    assert estimate.call_args_list[1].kwargs["track_override"] is candidate.track
    assert estimate.call_args_list[1].kwargs["track_override_scope"] == "window"


def test_ops_guided_estimator_warns_when_a_speed_mismatch_has_no_replacement():
    baseline = LCMFResult(status="accepted", angle_deg=10.7, track_speed_mph=130.0)

    with (
        patch("openflight.iwr6843.runtime.estimate_lcmf_v1", return_value=baseline),
        patch(
            "openflight.iwr6843.runtime.find_recovery_candidates",
            return_value=[],
        ),
    ):
        result = _runtime().process_shot(
            impact_timestamp=1.0,
            ball_speed_mph=100.0,
            club="9i",
        )

    assert result.measurement.angle_deg == pytest.approx(10.7)
    assert result.measurement.status == "accepted_track_speed_warning"


def test_ops_guided_estimator_withholds_a_track_that_is_not_the_ball():
    """A ~55 mph tee track must not publish a launch for a ~150 mph ball.

    On the 2026-08-24 Trackman drivers those walks read 14 to 19 deg high,
    and no OPS-speed candidate was available to replace them.
    """
    baseline = LCMFResult(status="accepted", angle_deg=27.7, track_speed_mph=55.0)

    with (
        patch("openflight.iwr6843.runtime.estimate_lcmf_v1", return_value=baseline),
        patch(
            "openflight.iwr6843.runtime.find_recovery_candidates",
            return_value=[],
        ),
    ):
        result = _runtime().process_shot(
            impact_timestamp=1.0,
            ball_speed_mph=150.0,
            club="driver",
        )

    assert result.measurement.status == "rejected_track_speed"
    assert result.measurement.accepted is False
    assert result.measurement.angle_deg == pytest.approx(27.7)


def test_ops_guided_estimator_preserves_baseline_when_candidate_search_fails():
    baseline = LCMFResult(status="accepted", angle_deg=10.7, track_speed_mph=130.0)

    with (
        patch("openflight.iwr6843.runtime.estimate_lcmf_v1", return_value=baseline),
        patch(
            "openflight.iwr6843.runtime.find_recovery_candidates",
            side_effect=ValueError("bad recovery input"),
        ),
    ):
        result = _runtime().process_shot(
            impact_timestamp=1.0,
            ball_speed_mph=100.0,
            club="9i",
        )

    assert result.measurement.angle_deg == pytest.approx(10.7)
    assert result.measurement.status == "accepted_track_speed_warning"


def test_ops_guided_estimator_rejects_a_below_horizon_candidate():
    baseline = LCMFResult(status="accepted", angle_deg=15.6, track_speed_mph=125.0)
    collapsed = LCMFResult(
        status="accepted_low_confidence_recovery",
        angle_deg=-0.1,
        track_speed_mph=100.0,
        n_frames=6,
    )
    plausible = LCMFResult(
        status="accepted_low_confidence_recovery",
        angle_deg=9.4,
        track_speed_mph=99.0,
        n_frames=5,
        component_std_deg=2.5,
    )

    with (
        patch(
            "openflight.iwr6843.runtime.estimate_lcmf_v1",
            side_effect=[baseline, collapsed, plausible],
        ),
        patch(
            "openflight.iwr6843.runtime.find_recovery_candidates",
            return_value=[_candidate(100.0), _candidate(99.0)],
        ),
    ):
        result = _runtime().process_shot(
            impact_timestamp=1.0,
            ball_speed_mph=100.0,
            club="9i",
        )

    assert result.measurement.angle_deg == pytest.approx(9.4)
    assert result.measurement.status == "accepted_ops_guided"


def test_ops_guided_estimator_prefers_dual_channel_corroboration():
    baseline = LCMFResult(status="accepted", angle_deg=6.8, track_speed_mph=130.0)
    single = LCMFResult(
        status="accepted_low_confidence_recovery",
        angle_deg=4.6,
        track_speed_mph=100.0,
        n_frames=5,
        single_channel=True,
    )
    dual = LCMFResult(
        status="accepted_low_confidence_recovery",
        angle_deg=16.5,
        track_speed_mph=99.0,
        n_frames=6,
        component_std_deg=0.1,
    )

    with (
        patch(
            "openflight.iwr6843.runtime.estimate_lcmf_v1",
            side_effect=[baseline, single, dual],
        ),
        patch(
            "openflight.iwr6843.runtime.find_recovery_candidates",
            return_value=[_candidate(100.0), _candidate(99.0)],
        ),
    ):
        result = _runtime().process_shot(
            impact_timestamp=1.0,
            ball_speed_mph=100.0,
            club="9i",
        )

    assert result.measurement.angle_deg == pytest.approx(16.5)
    assert result.measurement.status == "accepted_ops_guided"


def test_club_path_receives_ball_tdm_sign():
    seen = {}

    def fake_club(raw, cal, **kw):
        seen.update(kw)
        return ClubPathResult(status="accepted", path_deg=2.0, confidence=0.8)

    class Measurement:
        tdm_sign_used = -1

    with (
        patch("openflight.iwr6843.runtime.estimate_lcmf_v1", return_value=Measurement()),
        patch("openflight.iwr6843.runtime.estimate_club_path", side_effect=fake_club),
    ):
        result = _runtime().process_shot(
            impact_timestamp=1.0, ball_speed_mph=100.0, club="7i", club_speed_mph=74.0
        )

    assert result.club_path.path_deg == 2.0
    assert seen["tdm_sign"] == -1
    assert seen["ops_club_speed_mph"] == 74.0


def test_club_path_receives_the_configured_azimuth_offset():
    """The aim offset must cross the runtime -> estimator boundary.

    Club path is an absolute angle and the offset enters additively, so a
    boresight that is not the target line shifts every reported path by that
    amount. Coverage stopped one step short on each side: test_server.py
    checks the CLI value reaches ``IWR6843Runtime.azimuth_offset_deg``, and the
    tests around this one check that ``tdm_sign`` and ``ops_club_speed_mph``
    reach ``estimate_club_path`` -- but nothing checked that *this* value
    crosses *that* boundary. Replacing ``aim_offset_deg=self.azimuth_offset_deg``
    with a literal ``0.0`` therefore left the entire suite green while silently
    reporting club path relative to boresight instead of the target line, which
    is precisely the error the flag exists to correct.

    A non-zero offset is required here: with 0.0 the assertion would pass
    against the hardcoded literal too.
    """
    seen = {}

    def fake_club(raw, cal, **kw):
        seen.update(kw)
        return ClubPathResult(status="accepted", path_deg=2.0, confidence=0.8)

    class Measurement:
        tdm_sign_used = 1

    with (
        patch("openflight.iwr6843.runtime.estimate_lcmf_v1", return_value=Measurement()),
        patch("openflight.iwr6843.runtime.estimate_club_path", side_effect=fake_club),
    ):
        _runtime(azimuth_offset_deg=1.5).process_shot(
            impact_timestamp=1.0, ball_speed_mph=100.0, club="7i", club_speed_mph=74.0
        )

    assert seen["aim_offset_deg"] == 1.5


def test_azimuth_offset_corrects_horizontal_launch():
    measurement = LCMFResult(
        status="accepted",
        angle_deg=18.0,
        horizontal_deg=3.3,
        horizontal_status="hlcmf_v0_accepted",
    )
    with patch("openflight.iwr6843.runtime.estimate_lcmf_v1", return_value=measurement):
        result = _runtime(azimuth_offset_deg=-3.0).process_shot(
            impact_timestamp=1.0,
            ball_speed_mph=100.0,
            club="9i",
            club_speed_mph=None,
        )

    # the horizontal offset is added (+ = boresight right of target line)
    assert result.measurement.horizontal_deg == pytest.approx(0.3)
    assert result.measurement.horizontal_raw_deg == pytest.approx(3.3)
    assert result.measurement.horizontal_frame == "target_line"


def test_lcmf_receives_the_configured_horizontal_phase_reference():
    seen = {}

    def fake_lcmf(raw, cal, **kwargs):
        seen.update(kwargs)
        return None

    with patch("openflight.iwr6843.runtime.estimate_lcmf_v1", side_effect=fake_lcmf):
        _runtime(horizontal_phase_reference_rad=-0.493587).process_shot(
            impact_timestamp=1.0,
            ball_speed_mph=100.0,
            club="7i",
        )

    assert seen["horizontal_phase_reference_rad"] == pytest.approx(-0.493587)


def test_club_path_receives_the_configured_horizontal_phase_reference():
    seen = {}

    def fake_club(raw, cal, **kwargs):
        seen.update(kwargs)
        return ClubPathResult(status="accepted", path_deg=2.0, confidence=0.8)

    class Measurement:
        tdm_sign_used = 1
        impact_t_s = 0.04

    with (
        patch("openflight.iwr6843.runtime.estimate_lcmf_v1", return_value=Measurement()),
        patch("openflight.iwr6843.runtime.estimate_club_path", side_effect=fake_club),
    ):
        _runtime(horizontal_phase_reference_rad=-0.493587).process_shot(
            impact_timestamp=1.0,
            ball_speed_mph=100.0,
            club="7i",
            club_speed_mph=74.0,
        )

    assert seen["phase_reference_rad"] == pytest.approx(-0.493587)


def test_falls_back_to_policy_sign_when_ball_has_none():
    seen = {}

    def fake_club(raw, cal, **kw):
        seen.update(kw)
        return ClubPathResult(status="accepted", path_deg=1.0)

    class Measurement:
        tdm_sign_used = None

    with (
        patch("openflight.iwr6843.runtime.estimate_lcmf_v1", return_value=Measurement()),
        patch("openflight.iwr6843.runtime.estimate_club_path", side_effect=fake_club),
    ):
        result = _runtime().process_shot(
            impact_timestamp=1.0, ball_speed_mph=100.0, club="7i", club_speed_mph=74.0
        )

    assert seen["tdm_sign"] == 1, "policy default is positive"
    assert result.club_path.status.endswith("tdm_sign_fallback")


def test_no_club_speed_skips_the_estimate():
    """Without OPS club speed there is no identity gate, so do not guess."""
    with patch("openflight.iwr6843.runtime.estimate_lcmf_v1", return_value=None):
        result = _runtime().process_shot(
            impact_timestamp=1.0, ball_speed_mph=100.0, club="7i", club_speed_mph=None
        )
    assert result.club_path is None


def test_per_shot_tilt_uses_a_calibration_copy_without_mutating_runtime():
    calibration = Calibration.identity()
    calibration.tee_range_m = 1.575
    runtime = IWR6843Runtime(
        capture_monitor=FakeMonitor(),
        calibration=calibration,
        net_range_m=4.064,
    )
    seen = {}

    def fake_lcmf(_raw, shot_calibration, **_kwargs):
        seen["calibration"] = shot_calibration
        return None

    with patch("openflight.iwr6843.runtime.estimate_lcmf_v1", side_effect=fake_lcmf):
        runtime.process_shot(
            impact_timestamp=1.0,
            ball_speed_mph=100.0,
            club="7i",
            tilt_deg=13.5,
        )

    assert seen["calibration"] is not calibration
    assert math.degrees(seen["calibration"].tilt_rad) == pytest.approx(13.5)
    assert calibration.tilt_rad == 0.0
    assert seen["calibration"].roll_rad == 0.0

    with patch("openflight.iwr6843.runtime.estimate_lcmf_v1", side_effect=fake_lcmf):
        runtime.process_shot(
            impact_timestamp=1.0,
            ball_speed_mph=100.0,
            club="7i",
            tilt_deg=13.5,
            roll_deg=-2.5,
        )

    assert math.degrees(seen["calibration"].roll_rad) == pytest.approx(-2.5)
    assert calibration.roll_rad == 0.0




def test_ball_estimate_receives_the_configured_tdm_sign_policy():
    """``tdm_sign_policy`` must cross the runtime -> LCMF boundary.

    Same trap as the azimuth-offset test above: the dataclass exposes a
    configurable ``tdm_sign_policy``, and the club-path fallback honors it,
    but the ball-estimate call passed a hardcoded ``"positive"`` literal.
    ``replay.replay_capture`` plumbs a caller-supplied policy end to end, so
    any non-default setting silently produced different live-vs-replay
    answers for the same capture. A non-default value is required here: with
    ``"positive"`` the assertion would pass against the literal too.
    """
    seen = {}

    def fake_lcmf(raw, cal, **kw):
        seen.update(kw)

        class Measurement:
            tdm_sign_used = 1

        return Measurement()

    with patch("openflight.iwr6843.runtime.estimate_lcmf_v1", side_effect=fake_lcmf):
        _runtime(tdm_sign_policy="auto").process_shot(
            impact_timestamp=1.0, ball_speed_mph=100.0, club="7i", club_speed_mph=None
        )

    assert seen["tdm_sign_policy"] == "auto"


def test_ball_estimate_receives_horizontal_phase_reference():
    seen = {}

    def fake_lcmf(raw, cal, **kwargs):
        seen.update(kwargs)
        return None

    with patch("openflight.iwr6843.runtime.estimate_lcmf_v1", side_effect=fake_lcmf):
        _runtime(horizontal_phase_reference_rad=-0.5).process_shot(
            impact_timestamp=1.0,
            ball_speed_mph=100.0,
            club="7i",
        )

    assert seen["horizontal_phase_reference_rad"] == pytest.approx(-0.5)


def test_azimuth_offset_corrects_horizontal_ball_launch():
    measurement = LCMFResult(
        status="accepted",
        angle_deg=18.0,
        horizontal_deg=3.3,
        horizontal_status="hlcmf_v0_accepted",
    )
    with patch("openflight.iwr6843.runtime.estimate_lcmf_v1", return_value=measurement):
        result = _runtime(azimuth_offset_deg=-3.0).process_shot(
            impact_timestamp=1.0,
            ball_speed_mph=100.0,
            club="9i",
        )

    # the horizontal offset is added (+ = boresight right of target line)
    assert result.measurement.horizontal_deg == pytest.approx(0.3)
    assert result.measurement.horizontal_raw_deg == pytest.approx(3.3)
    assert result.measurement.horizontal_frame == "target_line"


def test_sparse_noise_floor_reaches_the_prepared_capture():
    """Without it, the sparse cube's own median noise would be ~0."""

    class NoisyCapture(FakeCapture):
        noise_power = 7.5

    class NoisyMonitor(FakeMonitor):
        def capture_for_shot(self, _ts, timeout_s):
            return NoisyCapture()

    noise_calls = []
    vertical = SimpleNamespace(set_noise_power=noise_calls.append)
    runtime = IWR6843Runtime(
        capture_monitor=NoisyMonitor(),
        calibration=object(),
        net_range_m=4.064,
    )
    with (
        patch(
            "openflight.iwr6843.runtime.prepare_lcmf_capture",
            return_value=SimpleNamespace(vertical=vertical),
        ),
        patch("openflight.iwr6843.runtime.estimate_lcmf_v1", return_value=None),
    ):
        runtime.process_shot(impact_timestamp=1.0, ball_speed_mph=100.0, club="7i")

    assert noise_calls == [7.5]


def test_full_dump_keeps_its_own_noise_floor():
    noise_calls = []
    runtime = _runtime()
    with (
        patch(
            "openflight.iwr6843.runtime.prepare_lcmf_capture",
            return_value=SimpleNamespace(
                vertical=SimpleNamespace(set_noise_power=noise_calls.append)
            ),
        ),
        patch("openflight.iwr6843.runtime.estimate_lcmf_v1", return_value=None),
    ):
        runtime.process_shot(impact_timestamp=1.0, ball_speed_mph=100.0, club="7i")

    assert noise_calls == []


def test_onboard_only_capture_skips_the_host_pipeline_and_keeps_the_result():
    """Not --debug there is no readback: no LCMF, no club path, the board's result intact."""
    result = SimpleNamespace(verdict="valid")
    capture = SimpleNamespace(
        valid=False, raw=None, onboard_only=True, onboard_result=result, error=None
    )
    runtime = IWR6843Runtime(
        capture_monitor=SimpleNamespace(capture_for_shot=lambda _ts, timeout_s: capture),
        calibration=object(),
        net_range_m=4.064,
    )

    with patch("openflight.iwr6843.runtime.estimate_lcmf_v1") as lcmf:
        shot_result = runtime.process_shot(
            impact_timestamp=1.0, ball_speed_mph=100.0, club="7i", club_speed_mph=80.0
        )

    lcmf.assert_not_called()
    assert shot_result.measurement is None and shot_result.club_path is None
    assert shot_result.onboard is result


@pytest.mark.parametrize("single_channel", [True, False])
def test_ops_guided_conflicting_angles_do_not_become_launch_depth_or_club_timing(single_channel):
    baseline = LCMFResult(status="accepted", angle_deg=33.3, track_speed_mph=60.0)
    candidates = [_candidate(100.0), _candidate(102.0)]
    recoveries = [
        LCMFResult(
            status="accepted_low_confidence_recovery",
            angle_deg=angle,
            raw_angle_deg=angle,
            track_speed_mph=candidate.track.speed_mph,
            n_frames=7,
            single_channel=single_channel,
            horizontal_deg=4.0,
            horizontal_confidence=0.95,
            horizontal_status="hlcmf_v3_accepted",
            tdm_sign_used=1,
            impact_t_s=candidate.impact_s,
            range_evidence=BallRangeEvidence(
                candidate.track, SimpleNamespace(), candidate.impact_s
            ),
        )
        for angle, candidate in zip((13.8, 39.1), candidates)
    ]

    with (
        patch("openflight.iwr6843.runtime.estimate_lcmf_v1", side_effect=[baseline, *recoveries]),
        patch("openflight.iwr6843.runtime.find_recovery_candidates", return_value=candidates),
        patch("openflight.iwr6843.runtime.estimate_club_path", return_value=None) as club,
    ):
        result = _runtime().process_shot(
            impact_timestamp=1.0, ball_speed_mph=100.0, club="7i", club_speed_mph=74.0
        )

    measurement = result.measurement
    assert not measurement.accepted
    assert measurement.status == "rejected_ops_guided_angle_ambiguous"
    assert measurement.angle_deg is None
    assert measurement.horizontal_deg is None
    assert camera_horizontal_input(measurement) == (None, None)
    assert accepted_range_evidence(measurement.range_evidence) is None
    assert measurement.impact_t_s is None
    assert club.call_args.kwargs["impact_t_s"] is None
    assert measurement.track_ambiguity["angle_spread_deg"] == pytest.approx(25.3)
    assert len(measurement.to_dict()["track_ambiguity"]["candidates"]) == 2
    assert baseline.accepted and all(item.accepted for item in recoveries)


@pytest.mark.parametrize("spread, accepted", [(7.9, True), (8.0, True), (8.1, False)])
def test_ops_guided_recovery_uses_the_existing_channel_disagreement_budget(spread, accepted):
    baseline = LCMFResult(status="accepted", angle_deg=33.3, track_speed_mph=60.0)
    candidates = [_candidate(100.0), _candidate(102.0)]
    recoveries = [
        LCMFResult(
            status="accepted_low_confidence_recovery",
            angle_deg=angle,
            track_speed_mph=c.track.speed_mph,
            n_frames=7,
            single_channel=True,
        )
        for angle, c in zip((13.0, 13.0 + spread), candidates)
    ]

    with (
        patch("openflight.iwr6843.runtime.estimate_lcmf_v1", side_effect=[baseline, *recoveries]),
        patch("openflight.iwr6843.runtime.find_recovery_candidates", return_value=candidates),
    ):
        measurement = (
            _runtime()
            .process_shot(impact_timestamp=1.0, ball_speed_mph=100.0, club="7i")
            .measurement
        )

    assert measurement.accepted is accepted
    if accepted:
        assert measurement.angle_deg == pytest.approx(13.0)
