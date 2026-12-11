"""Club path from a Cartesian linear fit across pre-impact frames.

Club path is a direction of travel, so it needs samples over time. Fitting
Cartesian x/y (rather than the azimuth angle or its rate) means a constant
per-element phase error cancels out of the path — which matters because the
shipped array calibration was measured on a different board — and it means
the fit carries no bias from where in the window the samples happen to sit
(see openflight.iwr6843.club's module docstring for why).

Sign convention under test (TrackMan, right-handed): positive = in-to-out.
"""

import math

import numpy as np
import pytest
from iwr6843_synth import (
    FRAME_PERIOD_S,
    IMPACT_S,
    OPS_CLUB_MPH,
    synth_club_dump as _synth_club,
)

from openflight.iwr6843 import club, doa, tracking, trajectory
from openflight.iwr6843.calibration import Calibration
from openflight.iwr6843.dump import SAMPLE_RANGE_FFT_IQ16, pack_dump, parse_dump
from openflight.iwr6843.shot import (
    TX2_LOOP_PERIOD_S,
    geometry_from_header,
    is_range_snapshot,
    project_tx_pair,
)

# The fixture's club speed and the OPS club speed handed to the estimator must
# agree, or the projection gate rejects the fixture rather than the defect
# under test. The synthetic club travels almost straight down the boresight, so
# its projection factor is ~cos(path_deg), i.e. ~1.0.


def test_range_evidence_is_not_serialized_to_session_json():
    track = tracking.BallTrack(
        speed_ms=35.0,
        slope_bins=700.0,
        intercept_bins=20.0,
        rms_bins=0.2,
        n_inliers=20,
        t_first=0.0,
        t_last=0.02,
        low_confidence=False,
    )
    geometry = tracking.Geometry(
        n_frames=10,
        chirps_per_frame=36,
        n_tx=3,
        n_rx=4,
        n_samples=32,
        frame_period_s=0.002,
        trigger_frame=0,
    )
    result = club.ClubPathResult(
        status="accepted",
        path_deg=2.0,
        range_evidence=club.ClubRangeEvidence(track, geometry, 0.012),
    )

    payload = result.to_dict()

    assert payload["path_deg"] == 2.0
    assert "range_evidence" not in payload


def _cal(tee_range_m=1.372):
    cal = Calibration.load("config/iwr6843_calibration_reference.json")
    cal.tee_range_m = tee_range_m
    # mount height these synthetic tracks were built for
    cal.meta["radar_height_m"] = 0.1524
    return cal


@pytest.mark.parametrize("path_deg", [0.0, 4.0, -4.0, 8.0, -8.0, 12.0, -12.0])
def test_recovers_known_path(path_deg):
    """path_deg = atan2(v_y, v_x) is EXACT for straight-line motion at constant
    velocity -- x(t) and y(t) are each exactly linear in time, so a linear fit's
    slope carries no window-position bias (see club.py's module docstring). The
    tolerance here covers this fixture's own discretization (range-bin
    quantization, the RANSAC track's tol=1.2-bin inlier gate, the small-angle
    phase->azimuth inversion), not residual model bias: observed error grows
    from ~0.034 deg at 4 deg to ~0.30 deg at 12 deg, not the 1.2-3.5 deg
    scale error the earlier (angle-rate) formulation produced at the same
    angles.
    """
    result = club.estimate_club_path(
        _synth_club(path_deg),
        _cal(),
        ops_club_speed_mph=OPS_CLUB_MPH,
        impact_t_s=IMPACT_S,
        tdm_sign=1,
    )
    assert result.status == "accepted", result.status
    assert result.path_deg == pytest.approx(path_deg, abs=0.4)


def test_sign_convention_is_in_to_out_positive():
    """A club moving rightward relative to the target line reads positive."""
    out_in = club.estimate_club_path(
        _synth_club(-6.0), _cal(), ops_club_speed_mph=OPS_CLUB_MPH, impact_t_s=IMPACT_S, tdm_sign=1
    )
    in_out = club.estimate_club_path(
        _synth_club(6.0), _cal(), ops_club_speed_mph=OPS_CLUB_MPH, impact_t_s=IMPACT_S, tdm_sign=1
    )
    assert in_out.path_deg > 0 > out_in.path_deg


def test_experimental_path_candidate_unwraps_vertical_references_through_time():
    """The debug candidate recovers motion without the +/-pi midpoint flip."""
    path_deg = 5.0
    times = np.repeat(np.arange(6, dtype=float) * 0.002, 3)
    frames = np.repeat(np.arange(6), 3)
    ranges = 1.0 + 25.0 * times
    y = np.tan(np.radians(path_deg)) * (ranges - 1.0)
    azimuth = np.arctan2(y, ranges)
    horizontal_phase = -math.pi * np.sin(azimuth)
    vertical_phase = np.linspace(2.6, 3.8, times.size)
    phase_tx1 = np.angle(np.exp(1j * (horizontal_phase + vertical_phase / 2.0)))
    phase_tx3 = np.angle(np.exp(1j * (horizontal_phase - vertical_phase / 2.0)))

    candidate, status, residual = club.experimental_path_candidate(
        times,
        ranges,
        phase_tx1,
        phase_tx3,
        frames,
    )

    assert status == "candidate_available"
    assert candidate == pytest.approx(path_deg, abs=0.5)
    assert residual is not None and residual < 0.2


def test_aim_offset_is_added():
    """The aim offset is added to club path (+ = boresight right of the target line)."""
    without = club.estimate_club_path(
        _synth_club(0.0), _cal(), ops_club_speed_mph=OPS_CLUB_MPH, impact_t_s=IMPACT_S, tdm_sign=1
    )
    with_offset = club.estimate_club_path(
        _synth_club(0.0),
        _cal(),
        ops_club_speed_mph=OPS_CLUB_MPH,
        impact_t_s=IMPACT_S,
        tdm_sign=1,
        aim_offset_deg=2.0,
    )
    assert with_offset.path_deg == pytest.approx(without.path_deg + 2.0, abs=0.01)
    assert without.club_path_frame == "unit_boresight"
    assert with_offset.club_path_frame == "target_line"
    assert without.to_dict()["club_path_frame"] == "unit_boresight"


def test_phase_reference_removes_board_electrical_phase_bias():
    phase_bias_rad = -0.621138
    result = club.estimate_club_path(
        _synth_club(4.0, phase_bias_rad=phase_bias_rad),
        _cal(),
        ops_club_speed_mph=OPS_CLUB_MPH,
        impact_t_s=IMPACT_S,
        phase_reference_rad=phase_bias_rad,
        tdm_sign=1,
    )

    assert result.status == "accepted"
    assert result.path_deg == pytest.approx(4.0, abs=0.35)


def test_result_serialises():
    result = club.estimate_club_path(
        _synth_club(3.0), _cal(), ops_club_speed_mph=OPS_CLUB_MPH, impact_t_s=IMPACT_S, tdm_sign=1
    )
    payload = result.to_dict()
    assert payload["status"] == "accepted"
    assert set(payload) >= {
        "status",
        "path_deg",
        "candidate_path_deg",
        "candidate_attack_angle_deg",
        "confidence",
        "azimuth_rate_dps",
        "range_rate_ms",
        "club_range_m",
        "n_frames",
        "n_snapshots",
        "fit_residual_deg",
        "track_rms_bins",
        "track_inliers",
        "track_span_s",
    }


def test_attack_window_uses_four_preceding_frames_and_full_impact_frame():
    geo = tracking.Geometry(
        n_frames=18,
        chirps_per_frame=36,
        n_tx=3,
        n_rx=4,
        n_samples=128,
        frame_period_s=0.002,
        trigger_frame=0,
        loop_period_s=TX2_LOOP_PERIOD_S,
        frame_time_offsets_s=tuple(frame * 0.002 for frame in range(18)),
    )

    window = club.impact_centered_attack_window_s(geo, 0.0188)

    assert window is not None
    lo_s, hi_s = window
    assert lo_s == pytest.approx(0.010)
    assert hi_s == pytest.approx(0.018 + 12 * TX2_LOOP_PERIOD_S)
    assert hi_s < 0.020, "the first frame strictly after impact must be excluded"


def test_impact_window_selector_allows_independent_post_impact_frames():
    geo = tracking.Geometry(
        n_frames=18,
        chirps_per_frame=36,
        n_tx=3,
        n_rx=4,
        n_samples=128,
        frame_period_s=0.002,
        trigger_frame=0,
        loop_period_s=TX2_LOOP_PERIOD_S,
        frame_time_offsets_s=tuple(frame * 0.002 for frame in range(18)),
    )

    attack = club.impact_centered_window_s(geo, 0.0188, pre_frames=4, post_frames=0)
    path = club.impact_centered_window_s(geo, 0.0188, pre_frames=4, post_frames=1)

    assert attack == pytest.approx((0.010, 0.018 + 12 * TX2_LOOP_PERIOD_S))
    assert path == pytest.approx((0.010, 0.020 + 12 * TX2_LOOP_PERIOD_S))


def test_attack_candidate_fits_only_the_impact_centered_window(monkeypatch):
    geo = tracking.Geometry(
        n_frames=18,
        chirps_per_frame=36,
        n_tx=3,
        n_rx=4,
        n_samples=128,
        frame_period_s=0.002,
        trigger_frame=0,
        loop_period_s=TX2_LOOP_PERIOD_S,
        frame_time_offsets_s=tuple(frame * 0.002 for frame in range(18)),
    )
    track = tracking.BallTrack(
        speed_ms=30.0,
        slope_bins=640.0,
        intercept_bins=20.0,
        rms_bins=0.1,
        n_inliers=40,
        t_first=0.006,
        t_last=0.0188,
        low_confidence=False,
    )
    points = [
        doa.AnglePoint(t_s=t_s, range_m=1.0, theta_rad=0.0, snr=20.0, n_summed=1)
        for t_s in (0.009, 0.010, 0.012, 0.014, 0.016, 0.0185, 0.0195, 0.020)
    ]
    seen = {}

    def fake_angle_points(_mti, extended_track, _geo, _cal, **_kwargs):
        seen["track_t_last"] = extended_track.t_last
        return points

    def fake_fit_tee(selected, _cal, *, min_points):
        seen["times"] = [point.t_s for point in selected]
        seen["min_points"] = min_points
        return trajectory.TrajectoryFit(
            method="tee",
            launch_angle_deg=-4.5,
            n_points=len(selected),
            h_rms_m=0.01,
            launch_cross_m=1.0,
        )

    monkeypatch.setattr(doa, "angle_points", fake_angle_points)
    monkeypatch.setattr(trajectory, "fit_tee", fake_fit_tee)

    angle, status, n_points, _rms = club.estimate_attack_angle_candidate(
        np.zeros((18, 24, 4, 128), dtype=complex),
        track,
        geo,
        _cal(),
        impact_t_s=0.0188,
        tdm_sign=1,
    )

    assert angle == pytest.approx(-4.5)
    assert status == "candidate_available"
    assert n_points == 6
    assert seen["times"] == [0.010, 0.012, 0.014, 0.016, 0.0185, 0.0195]
    assert seen["track_t_last"] == pytest.approx(0.018 + 12 * TX2_LOOP_PERIOD_S)
    assert seen["min_points"] == 4


# --- Failure modes -----------------------------------------------------
#
# Every rejection below must leave path_deg at None without corrupting the
# evidence fields (range_rate_ms, track_inliers, n_snapshots, ...) that a
# caller or session log might still want to record.


def test_two_tx_dump_is_rejected():
    """Club path needs TX2; a 2-TX dump has no horizontal aperture."""
    cube = np.zeros((18, 24, 4, 128), dtype=complex)
    cube[:, :, :, 30] = 1000.0
    raw = pack_dump(cube, n_tx=2, version=3, frame_period_us=4000, sample_fmt=SAMPLE_RANGE_FFT_IQ16)
    result = club.estimate_club_path(
        raw, _cal(), ops_club_speed_mph=OPS_CLUB_MPH, impact_t_s=IMPACT_S
    )
    assert result.status == "rejected_requires_three_tx"
    assert result.path_deg is None


def test_empty_dump_reports_no_club_track():
    cube = np.zeros((18, 36, 4, 128), dtype=complex)
    raw = pack_dump(cube, n_tx=3, version=3, frame_period_us=4000, sample_fmt=SAMPLE_RANGE_FFT_IQ16)
    result = club.estimate_club_path(
        raw, _cal(), ops_club_speed_mph=OPS_CLUB_MPH, impact_t_s=IMPACT_S
    )
    assert result.status == "rejected_no_club_track"
    assert result.path_deg is None


def test_club_speed_mismatch_is_rejected():
    """A rejected identity gate retains its debug-only path candidate."""
    result = club.estimate_club_path(
        _synth_club(0.0), _cal(), ops_club_speed_mph=20.0, impact_t_s=IMPACT_S, tdm_sign=1
    )
    assert result.status == "rejected_club_speed_mismatch"
    assert result.path_deg is None
    assert result.candidate_path_deg == pytest.approx(0.0, abs=0.5)
    assert result.range_rate_ms is not None, "evidence must survive the rejection"


def test_rejections_carry_their_evidence():
    """A threshold that rejects a value must record the value it rejected."""
    result = club.estimate_club_path(
        _synth_club(0.0), _cal(), ops_club_speed_mph=20.0, impact_t_s=IMPACT_S, tdm_sign=1
    )
    payload = result.to_dict()
    assert payload["range_rate_ms"] is not None
    assert payload["track_inliers"] is not None


def test_short_ring_reports_no_pre_impact_frames():
    """Impact beyond the end of the ring cannot produce club path.

    A 4-frame ring spans 16 ms, so an impact at IMPACT_S (24 ms) is not in
    this capture at all and no approach history can be extracted from it.
    """
    cube = np.zeros((4, 36, 4, 128), dtype=complex)
    cube[:, :, :, 30] = 1000.0
    raw = pack_dump(cube, n_tx=3, version=3, frame_period_us=4000, sample_fmt=SAMPLE_RANGE_FFT_IQ16)
    result = club.estimate_club_path(
        raw, _cal(), ops_club_speed_mph=OPS_CLUB_MPH, impact_t_s=IMPACT_S
    )
    assert result.status == "rejected_no_pre_impact_frames"


def test_impact_at_ring_start_reports_no_pre_impact_frames():
    """Impact at slot 0 means no approach history was retained."""
    result = club.estimate_club_path(
        _synth_club(0.0), _cal(), ops_club_speed_mph=OPS_CLUB_MPH, impact_t_s=0.0, tdm_sign=1
    )
    assert result.status == "rejected_no_pre_impact_frames"
    assert result.path_deg is None


def test_missing_impact_time_is_rejected():
    """Without a located impact there is nothing to anchor the window to.

    The caller derives this from the ball's own range walk
    (shot.impact_time_s). When the ball tracker produced nothing usable, club
    path must decline rather than fall back to a fixed ring slot -- guessing
    the slot is the defect this whole change exists to remove.
    """
    result = club.estimate_club_path(
        _synth_club(0.0), _cal(), ops_club_speed_mph=OPS_CLUB_MPH, impact_t_s=None, tdm_sign=1
    )
    assert result.status == "rejected_no_impact_time"
    assert result.path_deg is None


@pytest.mark.parametrize("t_impact_s", [0.0134, 0.020, 0.030])
def test_recovers_path_wherever_impact_lands(t_impact_s):
    """The window must follow impact, not sit at a fixed ring slot.

    0.0134 s is the median impact instant measured across the 2026-07-25
    sessions -- a case the slot-anchored window got wrong on every real shot.
    """
    result = club.estimate_club_path(
        _synth_club(5.0, t_impact_s=t_impact_s),
        _cal(),
        ops_club_speed_mph=OPS_CLUB_MPH,
        impact_t_s=t_impact_s,
        tdm_sign=1,
    )
    assert result.status == "accepted", result.to_dict()
    assert result.path_deg == pytest.approx(5.0, abs=0.5)


def test_early_impact_starves_the_fit_rather_than_guessing():
    """An impact too early in the ring leaves too few frames, and says so.

    This is the residual limit that only more pre-trigger frames can fix, and
    the reason RING_FRAMES moved 18 -> 25 (see the 2026-07-27 design doc). On
    the old ring, impact at 10 ms leaves 3 frames against CLUB_MIN_FRAMES=4.
    The estimator must decline and record the count it had, not stretch the
    window past impact to manufacture one.
    """
    result = club.estimate_club_path(
        _synth_club(5.0, t_impact_s=0.010),
        _cal(),
        ops_club_speed_mph=OPS_CLUB_MPH,
        impact_t_s=0.010,
        tdm_sign=1,
    )
    assert result.status == "rejected_insufficient_snapshots"
    assert result.path_deg is None
    assert result.n_frames == 3, "the frame count that failed must be recorded"
    assert result.n_snapshots > 0


def test_window_handed_to_the_tracker_ends_at_impact(monkeypatch):
    """The search window must never extend past impact.

    Asserted on the window itself rather than on the recovered angle: this
    fixture models unbroken straight-line motion, so post-impact samples lie
    on the same line and a straddling window would still fit them. Real clubs
    decelerate and the ball appears, which is what made the slot-anchored
    window read the follow-through -- a synthetic fixture cannot reproduce
    that, so pin the contract that prevents it instead.
    """
    seen: list[tuple[float, float]] = []
    real_find_club = club.find_club

    def spy(mti, geo, *, tee_range_m, window_s, ops_club_speed_mph, impact_t_s, **kwargs):
        seen.append(window_s)
        return real_find_club(
            mti,
            geo,
            tee_range_m=tee_range_m,
            window_s=window_s,
            ops_club_speed_mph=ops_club_speed_mph,
            impact_t_s=impact_t_s,
            **kwargs,
        )

    monkeypatch.setattr(club, "find_club", spy)
    impact_s = 0.030  # far enough in that the window start is not clamped to 0
    club.estimate_club_path(
        _synth_club(5.0, t_impact_s=impact_s),
        _cal(),
        ops_club_speed_mph=OPS_CLUB_MPH,
        impact_t_s=impact_s,
        tdm_sign=1,
    )

    assert seen, "find_club was never called"
    lo, hi = seen[0]
    assert hi == pytest.approx(impact_s), "window must end at impact"
    assert lo == pytest.approx(impact_s - club.PRE_IMPACT_FRAMES * FRAME_PERIOD_S)


def test_club_search_uses_ops_speed_before_selecting_track(monkeypatch):
    """The improved OPS reading must narrow candidate generation, not only reject later."""
    geo = tracking.Geometry(
        n_frames=18,
        chirps_per_frame=36,
        n_tx=3,
        n_rx=4,
        n_samples=128,
        frame_period_s=FRAME_PERIOD_S,
        trigger_frame=0,
    )
    impact_s = 0.030
    ops_speed_ms = 80.0 / club.MPH_PER_MS
    track = tracking.BallTrack(
        speed_ms=ops_speed_ms * 0.95,
        slope_bins=ops_speed_ms * 0.95 / geo.range_res_m,
        intercept_bins=(1.372 / geo.range_res_m)
        - (ops_speed_ms * 0.95 / geo.range_res_m) * impact_s,
        rms_bins=0.15,
        n_inliers=30,
        t_first=0.018,
        t_last=impact_s,
        low_confidence=False,
    )
    calls = []

    def fake_find_ball(_mti, _geo, **kwargs):
        calls.append(kwargs)
        return track

    monkeypatch.setattr(tracking, "find_ball", fake_find_ball)
    selection = club.find_club(
        np.zeros((18, 2, 12, 4, 128), dtype=complex),
        geo,
        tee_range_m=1.372,
        window_s=(0.018, impact_s),
        ops_club_speed_mph=80.0,
        impact_t_s=impact_s,
    )

    assert selection is not None
    assert selection.mode == "ops_speed_prior"
    assert len(calls) == 1
    assert calls[0]["speed_bounds_ms"] == pytest.approx(
        tuple(ops_speed_ms * ratio for ratio in club.CLUB_SPEED_PROJECTION_RANGE)
    )
    assert calls[0]["min_ball_ms"] == pytest.approx(ops_speed_ms * club.CLUB_PREFERRED_SPEED_RATIO)
    assert selection.speed_ratio == pytest.approx(0.95)
    assert selection.impact_error_m == pytest.approx(0.0, abs=1e-9)


def test_club_search_falls_back_when_ops_prior_finds_no_track(monkeypatch):
    """A sparse speed-prior search may fall back without hiding its provenance."""
    geo = tracking.Geometry(18, 36, 3, 4, 128, FRAME_PERIOD_S, 0)
    impact_s = 0.030
    fallback_track = tracking.BallTrack(
        speed_ms=25.0,
        slope_bins=25.0 / geo.range_res_m,
        intercept_bins=(1.372 / geo.range_res_m) - (25.0 / geo.range_res_m) * impact_s,
        rms_bins=0.2,
        n_inliers=18,
        t_first=0.018,
        t_last=impact_s,
        low_confidence=False,
    )
    calls = []

    def fake_find_ball(_mti, _geo, **kwargs):
        calls.append(kwargs)
        return None if len(calls) == 1 else fallback_track

    monkeypatch.setattr(tracking, "find_ball", fake_find_ball)
    selection = club.find_club(
        np.zeros((18, 2, 12, 4, 128), dtype=complex),
        geo,
        tee_range_m=1.372,
        window_s=(0.018, impact_s),
        ops_club_speed_mph=80.0,
        impact_t_s=impact_s,
    )

    assert selection is not None
    assert selection.mode == "broad_fallback"
    assert len(calls) == 2
    assert calls[1]["speed_bounds_ms"] == club.CLUB_SPEED_BOUNDS_MS


def test_impact_contact_mismatch_is_rejected_but_retains_candidates(monkeypatch):
    """A track that cannot reach the tee at impact is not promoted as club data."""
    real_find_club = club.find_club

    def shifted_selection(*args, **kwargs):
        selection = real_find_club(*args, **kwargs)
        assert selection is not None
        selection.impact_error_m = club.CLUB_MAX_IMPACT_ERROR_M + 0.01
        return selection

    monkeypatch.setattr(club, "find_club", shifted_selection)
    result = club.estimate_club_path(
        _synth_club(4.0),
        _cal(),
        ops_club_speed_mph=OPS_CLUB_MPH,
        impact_t_s=IMPACT_S,
        tdm_sign=1,
    )

    assert result.status == "rejected_impact_contact_mismatch"
    assert result.path_deg is None
    assert result.candidate_path_deg is not None
    assert result.candidate_attack_angle_deg is not None
    assert result.track_impact_error_m > club.CLUB_MAX_IMPACT_ERROR_M


def test_club_path_samples_four_preceding_frames_and_full_impact_frame(monkeypatch):
    """Path phase uses the impact window without widening club detection."""
    sampled_frames: set[int] = set()
    real_reference_phases = doa.tx2_reference_phases_at

    def spy_reference_phases(tdm, frame, loop, local_bin, **kwargs):
        sampled_frames.add(frame)
        return real_reference_phases(tdm, frame, loop, local_bin, **kwargs)

    monkeypatch.setattr(doa, "tx2_reference_phases_at", spy_reference_phases)
    club.estimate_club_path(
        _synth_club(5.0),
        _cal(),
        ops_club_speed_mph=OPS_CLUB_MPH,
        impact_t_s=IMPACT_S,
        tdm_sign=1,
    )

    impact_frame = int(IMPACT_S / FRAME_PERIOD_S)
    assert sampled_frames == set(range(impact_frame - 4, impact_frame + 1))
    assert impact_frame + 1 not in sampled_frames


def test_club_path_policy_includes_post_frame_with_separate_velocity(monkeypatch):
    """Post-impact phase uses an explicit reduced-speed segment, not pre-impact extrapolation."""
    samples: list[tuple[int, float]] = []
    real_reference_phases = doa.tx2_reference_phases_at

    def spy_reference_phases(tdm, frame, loop, local_bin, **kwargs):
        samples.append((frame, kwargs["velocity_ms"]))
        return real_reference_phases(tdm, frame, loop, local_bin, **kwargs)

    monkeypatch.setattr(doa, "tx2_reference_phases_at", spy_reference_phases)
    policy = club.ClubWindowPolicy(path_post_frames=1, path_post_speed_scale=0.8)
    club.estimate_club_path(
        _synth_club(5.0),
        _cal(),
        ops_club_speed_mph=OPS_CLUB_MPH,
        impact_t_s=IMPACT_S,
        tdm_sign=1,
        window_policy=policy,
    )

    impact_frame = int(IMPACT_S / FRAME_PERIOD_S)
    sampled_frames = {frame for frame, _velocity in samples}
    assert impact_frame + 1 in sampled_frames
    pre_velocity = np.median([velocity for frame, velocity in samples if frame < impact_frame])
    post_velocity = np.median([velocity for frame, velocity in samples if frame > impact_frame])
    assert post_velocity == pytest.approx(pre_velocity * 0.8, rel=0.03)


def test_insufficient_snapshots_is_rejected(monkeypatch):
    monkeypatch.setattr(club, "CLUB_MIN_SNAPSHOTS", 10_000)
    result = club.estimate_club_path(
        _synth_club(0.0), _cal(), ops_club_speed_mph=OPS_CLUB_MPH, impact_t_s=IMPACT_S, tdm_sign=1
    )
    assert result.status == "rejected_insufficient_snapshots"
    assert result.n_snapshots > 0, "the count that failed must be recorded"


def test_azimuth_fit_residual_is_rejected(monkeypatch):
    monkeypatch.setattr(club, "CLUB_MAX_AZIMUTH_FIT_RESIDUAL_DEG", 1e-9)
    result = club.estimate_club_path(
        _synth_club(4.0), _cal(), ops_club_speed_mph=OPS_CLUB_MPH, impact_t_s=IMPACT_S, tdm_sign=1
    )
    assert result.status == "rejected_azimuth_fit"
    assert result.fit_residual_deg is not None


def test_phase_span_is_rejected(monkeypatch):
    """An azimuth swing beyond what a clubhead can travel is a broken track."""
    monkeypatch.setattr(club, "CLUB_MAX_PHASE_SPAN_RAD", 1e-9)
    result = club.estimate_club_path(
        _synth_club(4.0), _cal(), ops_club_speed_mph=OPS_CLUB_MPH, impact_t_s=IMPACT_S, tdm_sign=1
    )
    assert result.status == "rejected_phase_span"
    assert result.phase_span_rad is not None, "the span that failed must be recorded"


def test_club_search_does_not_fit_the_ball():
    """A fast late mover must not be reported as club path.

    The ball's radial speed (40 m/s) sits inside CLUB_SPEED_BOUNDS_MS, so
    only the pre-impact time window separates it from a real club track.
    """
    n_frames, loops, n_rx, n_tx, n_samples = 18, 12, 4, 3, 128
    res = 6.0 / n_samples
    cube = np.zeros((n_frames, loops * n_tx, n_rx, n_samples), dtype=complex)
    for frame in range(n_frames):
        for loop in range(loops):
            t = frame * 4e-3 + loop * 90e-6
            if t < 0.030:  # nothing before the ball launches
                continue
            bin_at = int((1.5 + 40.0 * (t - 0.030)) / res)
            if 0 <= bin_at < n_samples:
                cube[frame, loop * n_tx : (loop + 1) * n_tx, :, bin_at] = 1000.0
    raw = pack_dump(
        cube,
        n_tx=n_tx,
        version=3,
        frame_period_us=4000,
        trigger_frame=0,
        sample_fmt=SAMPLE_RANGE_FFT_IQ16,
    )
    result = club.estimate_club_path(
        raw, _cal(), ops_club_speed_mph=OPS_CLUB_MPH, impact_t_s=IMPACT_S, tdm_sign=1
    )
    assert result.status != "accepted", (
        f"fitted a post-impact mover as club path: {result.to_dict()}"
    )
    assert result.status == "rejected_no_club_track", (
        "the narrow pre-impact window should see no signal at all (the ball "
        f"only appears after it), got {result.status}: {result.to_dict()}"
    )

    # Prove the fixture is sound and it really is the club search excluding
    # this mover, not a dud dump: the same cube yields a clean 40 m/s track
    # once the gate and window are widened to admit it.
    meta, cube = parse_dump(project_tx_pair(raw, (0, 2)))
    geo = geometry_from_header(meta, loop_period_s=TX2_LOOP_PERIOD_S)
    mti = tracking.mti_filter(cube, range_domain=is_range_snapshot(meta), geometry=geo)
    wide = tracking.find_ball(
        mti, geo, gates_m=((1.0, 5.0),), speed_bounds_ms=(20.0, 90.0), min_ball_ms=20.0
    )
    assert wide is not None and wide.speed_ms == pytest.approx(40.0, abs=3.0), (
        "the fixture's mover must be trackable with gates that admit it, "
        f"proving the club search (not a broken dump) excluded it; got {wide}"
    )


class TestRangeEvidenceStatus:
    """The club range track carries its own identity verdict to camera fusion."""

    @staticmethod
    def _estimate(offset=4.0, ops_club_speed_mph=OPS_CLUB_MPH):
        return club.estimate_club_path(
            _synth_club(offset),
            _cal(),
            ops_club_speed_mph=ops_club_speed_mph,
            impact_t_s=IMPACT_S,
            tdm_sign=1,
        )

    def test_accepted_track_evidence_is_accepted(self):
        result = self._estimate()
        assert result.status == "accepted"
        assert result.range_evidence.status == "accepted"

    def test_speed_mismatch_marks_the_track_rejected(self):
        result = self._estimate(0.0, ops_club_speed_mph=20.0)
        assert result.range_evidence is not None
        assert result.range_evidence.status == "rejected_club_speed_mismatch"

    def test_impact_contact_mismatch_marks_the_track_rejected(self, monkeypatch):
        real_find_club = club.find_club

        def shifted_selection(*args, **kwargs):
            selection = real_find_club(*args, **kwargs)
            selection.impact_error_m = club.CLUB_MAX_IMPACT_ERROR_M + 0.01
            return selection

        monkeypatch.setattr(club, "find_club", shifted_selection)
        assert self._estimate().range_evidence.status == "rejected_impact_contact_mismatch"

    def test_a_rejected_azimuth_does_not_reject_the_range_track(self, monkeypatch):
        # Camera fusion uses only the IWR range; a phase failure says nothing about it.
        monkeypatch.setattr(club, "CLUB_MAX_PHASE_SPAN_RAD", 1e-9)
        result = self._estimate()
        assert result.status == "rejected_phase_span"
        assert result.range_evidence.status == "accepted"
