"""IQ8 qualification stays replayable, provenance-bound, and non-promotional."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from openflight.iwr6843 import iq8_qualification as qualification, lcmf
from openflight.iwr6843.dump import (
    SAMPLE_RANGE_FFT_IQ8_VARIABLE_TIMED,
    SAMPLE_RANGE_FFT_IQ16_VARIABLE_TIMED,
    TEMP_REPORT_KEYS,
    pack_dump,
    parse_dump,
)
from scripts.iwr6843 import qualify_iq8 as cli

ROOT = Path(__file__).resolve().parents[1]


def _config(path: Path, capture_format: str) -> None:
    scale = "iq8Scale 128\n" if capture_format == "iq8" else ""
    path.write_text(
        "\n".join(
            [
                "dfeDataOutputMode 1",
                "channelCfg 15 7 0",
                "adcCfg 2 1",
                "profileCfg 0 60.0 7 3 38 0 0 100 1 128 4000 0 0 30",
                "chirpCfg 0 0 0 0 0 0 0 1",
                "chirpCfg 1 1 0 0 0 0 0 2",
                "chirpCfg 2 2 0 0 0 0 0 4",
                "frameCfg 0 2 12 0 2 1 0",
                f"captureFormat {capture_format}",
                scale.rstrip(),
                "phaseCaptureCfg 20 7 1 30 6 1 40 5 50 2 2",
                "sensorStart",
            ]
        ).replace("\n\n", "\n")
        + "\n",
        encoding="utf-8",
    )


def _pair_files(tmp_path: Path) -> tuple[Path, Path]:
    rng = np.random.default_rng(84)
    cube = 900 * (rng.standard_normal((4, 36, 4, 7)) + 1j * rng.standard_normal((4, 36, 4, 7)))
    cube[:, 0, 0, 0] = 16_200 + 16_200j
    common = {
        "n_tx": 3,
        "version": 6,
        "frame_period_us": 2000,
        "range_bin_starts": (20, 30, 40, 50),
        "range_bin_counts": (7, 6, 5, 5),
        "frame_time_offsets_us": (0, 2000, 4000, 8000),
    }
    iq16 = tmp_path / "pair-iq16.l3dump"
    iq8 = tmp_path / "pair-iq8.l3dump"
    (tmp_path / "source-cube.bin").write_bytes(cube.astype(np.complex128).tobytes())
    iq16.write_bytes(pack_dump(cube, sample_fmt=SAMPLE_RANGE_FFT_IQ16_VARIABLE_TIMED, **common))
    iq8.write_bytes(pack_dump(cube, sample_fmt=SAMPLE_RANGE_FFT_IQ8_VARIABLE_TIMED, **common))
    return iq16, iq8


def _manifest(
    tmp_path: Path,
    iq16: Path,
    iq8: Path,
    iq16_config: Path,
    iq8_config: Path,
) -> Path:
    source = tmp_path / "source-cube.bin"
    iq16_encoder = tmp_path / "iq16-encoder.txt"
    iq8_encoder = tmp_path / "iq8-encoder.txt"
    iq16_encoder.write_text("test pack_dump IQ16 encoder v1\n", encoding="utf-8")
    iq8_encoder.write_text("test pack_dump IQ8 encoder v1\n", encoding="utf-8")
    profile_sha256 = qualification._profile_contract(iq16_config)["measurement_profile_sha256"]
    assert (
        qualification._profile_contract(iq8_config)["measurement_profile_sha256"] == profile_sha256
    )
    iq16_metadata, _ = parse_dump(iq16.read_bytes())
    iq8_metadata, _ = parse_dump(iq8.read_bytes())
    cadence_sha256 = qualification._canonical_sha256(qualification._cadence_identity(iq16_metadata))
    assert (
        qualification._canonical_sha256(qualification._cadence_identity(iq8_metadata))
        == cadence_sha256
    )
    path = tmp_path / "pairs.json"
    path.write_text(
        json.dumps(
            {
                "schema": qualification.MANIFEST_SCHEMA,
                "experiment_id": "synthetic-contract-test",
                "pairs": [
                    {
                        "pair_id": "same-cube-001",
                        "match_basis": "same_raw_cube",
                        "comparison_provenance": {
                            "source": {
                                "kind": "raw_cube",
                                "id": "synthetic-cube-001",
                                "path": source.name,
                                "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                            },
                            "profile_identity": {
                                "id": "synthetic-3tx-2ms-4f",
                                "sha256": profile_sha256,
                            },
                            "cadence_identity": {
                                "id": "synthetic-4f-2ms",
                                "sha256": cadence_sha256,
                            },
                            "transformations": {
                                "iq16": {
                                    "operation": "encode_from_raw_cube",
                                    "tool": "openflight.pack_dump",
                                    "version": "test-v1",
                                    "provenance_path": iq16_encoder.name,
                                    "provenance_sha256": hashlib.sha256(
                                        iq16_encoder.read_bytes()
                                    ).hexdigest(),
                                },
                                "iq8": {
                                    "operation": "encode_from_raw_cube",
                                    "tool": "openflight.pack_dump",
                                    "version": "test-v1",
                                    "provenance_path": iq8_encoder.name,
                                    "provenance_sha256": hashlib.sha256(
                                        iq8_encoder.read_bytes()
                                    ).hexdigest(),
                                },
                            },
                        },
                        "iq16": {
                            "path": iq16.name,
                            "ball_speed_mph": 100.0,
                            "club_speed_mph": 75.0,
                            "club": "7i",
                        },
                        "iq8": {
                            "path": iq8.name,
                            "ball_speed_mph": 100.0,
                            "club_speed_mph": 75.0,
                            "club": "7i",
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def _report(tmp_path: Path, monkeypatch=None, *, missing: str | None = None) -> dict:
    tmp_path.mkdir(parents=True, exist_ok=True)
    iq16, iq8 = _pair_files(tmp_path)
    iq16_config = tmp_path / "iq16.cfg"
    iq8_config = tmp_path / "iq8.cfg"
    _config(iq16_config, "iq16")
    _config(iq8_config, "iq8")
    manifest = _manifest(tmp_path, iq16, iq8, iq16_config, iq8_config)
    if missing:
        {"iq16": iq16, "iq8": iq8}[missing].unlink()
    if monkeypatch is not None:
        calls = []

        def fake_estimators(raw, _calibration, capture, _runtime):
            calls.append(len(raw))
            accepted = len(raw) == iq16.stat().st_size
            return {
                "ball": {
                    "status": "accepted" if accepted else "rejected_quantized",
                    "accepted": accepted,
                    "launch_angle_deg": 18.0 if accepted else 18.25,
                    "horizontal_status": "accepted",
                    "horizontal_deg": 1.0,
                },
                "club": {
                    "status": "accepted",
                    "accepted": True,
                    "path_deg": 2.0 if accepted else 2.1,
                    "attack_angle_status": "accepted" if accepted else "rejected_quantized",
                    "candidate_attack_angle_deg": -3.0 if accepted else None,
                },
            }

        monkeypatch.setattr(qualification, "_run_estimators", fake_estimators)
    return qualification.build_qualification_report(
        manifest,
        calibration_path=ROOT / "config/iwr6843_calibration_reference.json",
        iq16_config_path=iq16_config,
        iq8_config_path=iq8_config,
        tee_range_m=1.575,
        net_range_m=4.064,
        repo_root=ROOT,
    )


def test_report_compares_transport_estimators_and_exact_provenance(tmp_path, monkeypatch):
    report = _report(tmp_path, monkeypatch)

    pair = report["pairs"][0]
    assert pair["status"] == "compared"
    assert (
        pair["iq8"]["transport"]["sample_payload_bytes"] * 2
        == pair["iq16"]["transport"]["sample_payload_bytes"]
    )
    assert pair["comparison"]["transport"]["theoretical_uart_s_saved"] > 0
    assert pair["comparison"]["estimators"]["status_changes"]["ball.status"] == {
        "iq16": "accepted",
        "iq8": "rejected_quantized",
    }
    assert pair["comparison"]["estimators"]["metric_deltas_iq8_minus_iq16"][
        "ball.launch_angle_deg"
    ] == pytest.approx(0.25)
    assert len(report["pairs"][0]["iq16"]["sha256"]) == 64
    assert report["provenance"]["runtime_inputs_sha256"]
    assert report["provenance"]["software"]["source_content_manifest_sha256"]
    assert report["qualification"]["status"] == "not_hardware_qualified"
    assert report["qualification"]["evidence_status"] == "complete"
    assert report["qualification"]["hardware_qualified"] is False
    assert report["qualification"]["production_default_may_change"] is False
    launch = report["aggregate"]["same_event_metric_parity"]["launch_angle_deg"]
    assert launch["declared_pairs"] == 1
    assert launch["both_available_rate"] == 1.0
    assert launch["paired_iq8_minus_iq16"]["mae"] == pytest.approx(0.25)
    attack = report["aggregate"]["same_event_metric_parity"]["attack_angle_deg"]
    assert attack["declared_pairs"] == 1
    assert attack["iq8_available_count"] == 0
    assert attack["both_available_rate"] == 0.0
    assert attack["status_agreement_rate"] == 0.0
    assert attack["paired_iq8_minus_iq16"]["count"] == 0
    assert report["aggregate"]["transport_totals"]["sample_payload_reduction_fraction"] == 0.5


def test_synthetic_pair_runs_the_complete_current_estimator_path(tmp_path):
    report = _report(tmp_path)

    pair = report["pairs"][0]
    assert pair["status"] == "compared", pair.get("failure")
    for representation in ("iq16", "iq8"):
        estimators = pair[representation]["estimators"]
        # the ball estimator is whatever version lcmf ships (per-antenna since v2)
        assert estimators["ball"]["estimator"] == lcmf.NAME
        assert estimators["ball"]["status"]
        assert estimators["club"]["status"]
        assert "processing_s" not in pair[representation]


def test_profile_mismatch_is_preserved_as_failed_evidence(tmp_path, monkeypatch):
    iq16, iq8 = _pair_files(tmp_path)
    iq16_config = tmp_path / "iq16.cfg"
    iq8_config = tmp_path / "iq8.cfg"
    _config(iq16_config, "iq16")
    _config(iq8_config, "iq8")
    manifest = _manifest(tmp_path, iq16, iq8, iq16_config, iq8_config)
    iq8_config.write_text(
        iq8_config.read_text(encoding="utf-8").replace(
            "frameCfg 0 2 12 0 2 1 0", "frameCfg 0 2 12 0 3 1 0"
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        qualification,
        "_repository_identity",
        lambda _root: {"source_content_manifest_sha256": "f" * 64},
    )

    report = qualification.build_qualification_report(
        manifest,
        calibration_path=ROOT / "config/iwr6843_calibration_reference.json",
        iq16_config_path=iq16_config,
        iq8_config_path=iq8_config,
        tee_range_m=1.575,
        net_range_m=4.064,
        repo_root=ROOT,
    )

    assert report["pairs"][0]["status"] == "error"
    assert report["pairs"][0]["failure"]["code"] == "capture_evaluation_failed"
    assert report["qualification"]["criteria"][0]["passed"] is False
    assert report["qualification"]["evidence_status"] == "incomplete"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("chirps_per_frame", 35),
        ("range_bin_starts", (30, 20, 40, 50)),
        ("range_bin_counts", (6, 7, 5, 5)),
        ("n_frames", 5),
        ("frame_time_offsets_us", (0, 2000, 4000, 6000)),
    ],
)
def test_profile_requires_exact_chirps_phase_schedule_and_timing(tmp_path, field, value):
    iq16, _iq8 = _pair_files(tmp_path)
    config = tmp_path / "iq16.cfg"
    _config(config, "iq16")
    metadata, _cube = parse_dump(iq16.read_bytes())
    metadata[field] = value

    with pytest.raises(ValueError):
        qualification._validate_profile(
            "iq16", metadata, qualification._profile_contract(config), iq16
        )


def test_manifest_refuses_incomplete_or_unverified_provenance(tmp_path):
    iq16, iq8 = _pair_files(tmp_path)
    iq16_config = tmp_path / "iq16.cfg"
    iq8_config = tmp_path / "iq8.cfg"
    _config(iq16_config, "iq16")
    _config(iq8_config, "iq8")
    manifest = _manifest(tmp_path, iq16, iq8, iq16_config, iq8_config)
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    transform = payload["pairs"][0]["comparison_provenance"]["transformations"]["iq8"]
    transform["provenance_sha256"] = "0" * 64
    manifest.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="does not match source bytes"):
        qualification.load_pair_manifest(manifest)


def test_same_event_derived_encoding_names_the_captured_source(tmp_path):
    iq16, iq8 = _pair_files(tmp_path)
    iq16_config = tmp_path / "iq16.cfg"
    iq8_config = tmp_path / "iq8.cfg"
    _config(iq16_config, "iq16")
    _config(iq8_config, "iq8")
    manifest = _manifest(tmp_path, iq16, iq8, iq16_config, iq8_config)
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    pair = payload["pairs"][0]
    pair["match_basis"] = "same_event_derived_encoding"
    pair["comparison_provenance"]["source"]["kind"] = "recorded_event"
    transforms = pair["comparison_provenance"]["transformations"]
    transforms["iq16"]["operation"] = "captured_event"
    transforms["iq8"].update({"operation": "derived_encoding", "source_representation": "iq16"})
    manifest.write_text(json.dumps(payload), encoding="utf-8")

    assert qualification.load_pair_manifest(manifest)["pairs"][0]["match_basis"] == (
        "same_event_derived_encoding"
    )
    transforms["iq8"]["source_representation"] = "iq8"
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="must name its source representation"):
        qualification.load_pair_manifest(manifest)


def test_declared_cadence_must_match_both_parsed_dumps(tmp_path, monkeypatch):
    iq16, iq8 = _pair_files(tmp_path)
    iq16_config = tmp_path / "iq16.cfg"
    iq8_config = tmp_path / "iq8.cfg"
    _config(iq16_config, "iq16")
    _config(iq8_config, "iq8")
    manifest = _manifest(tmp_path, iq16, iq8, iq16_config, iq8_config)
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["pairs"][0]["comparison_provenance"]["cadence_identity"]["sha256"] = "0" * 64
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(
        qualification,
        "_repository_identity",
        lambda _root: {"source_content_manifest_sha256": "f" * 64},
    )

    report = qualification.build_qualification_report(
        manifest,
        calibration_path=ROOT / "config/iwr6843_calibration_reference.json",
        iq16_config_path=iq16_config,
        iq8_config_path=iq8_config,
        tee_range_m=1.575,
        net_range_m=4.064,
        repo_root=ROOT,
    )

    assert report["pairs"][0]["status"] == "error"
    assert report["pairs"][0]["failure"]["code"] == "comparability_failed"


def test_evidence_hash_is_relocation_and_clock_independent(tmp_path, monkeypatch):
    monkeypatch.setattr(
        qualification,
        "_repository_identity",
        lambda _root: {"source_content_manifest_sha256": "f" * 64},
    )
    first = _report(tmp_path / "first", monkeypatch)
    second = _report(tmp_path / "second", monkeypatch)

    assert first == second
    assert first["evidence_sha256"] == second["evidence_sha256"]


def test_missing_pair_input_failure_is_relocation_identical(tmp_path, monkeypatch):
    monkeypatch.setattr(
        qualification,
        "_repository_identity",
        lambda _root: {"source_content_manifest_sha256": "f" * 64},
    )
    first = _report(tmp_path / "first", monkeypatch, missing="iq8")
    second = _report(tmp_path / "second", monkeypatch, missing="iq8")

    assert first == second
    assert first["pairs"][0]["failure"] == {
        "code": "capture_evaluation_failed",
        "exception_type": "FileNotFoundError",
        "stage": "capture_evaluation",
        "representation": "iq8",
        "input_id": "pair-iq8.l3dump",
    }


def test_distinct_swings_compare_each_estimate_only_to_its_reference(tmp_path, monkeypatch):
    iq16, iq8 = _pair_files(tmp_path)
    iq16_config = tmp_path / "iq16.cfg"
    iq8_config = tmp_path / "iq8.cfg"
    _config(iq16_config, "iq16")
    _config(iq8_config, "iq8")
    manifest = _manifest(tmp_path, iq16, iq8, iq16_config, iq8_config)
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    pair = payload["pairs"][0]
    pair["match_basis"] = "reference_matched_distinct_swings"
    pair.pop("comparison_provenance")
    match_provenance = tmp_path / "match-review.json"
    match_provenance.write_text('{"reviewed":true}\n', encoding="utf-8")
    pair["reference_match"] = {
        "id": "match-001",
        "method": "interleaved_same-club_speed-bin",
        "provenance_path": match_provenance.name,
        "provenance_sha256": hashlib.sha256(match_provenance.read_bytes()).hexdigest(),
    }
    references = {
        "iq16": ("event-16", "reference-16", (17.5, 0.5, 1.0, -2.0)),
        "iq8": ("event-8", "reference-8", (18.0, 0.75, 1.4, -2.5)),
    }
    for representation, (event_id, reference_id, values) in references.items():
        reference_path = tmp_path / f"{reference_id}.json"
        reference_path.write_text(json.dumps({"id": reference_id}), encoding="utf-8")
        capture = pair[representation]
        capture["event_id"] = event_id
        capture["reference"] = {
            "id": reference_id,
            "source": "independent-launch-monitor",
            "provenance_path": reference_path.name,
            "provenance_sha256": hashlib.sha256(reference_path.read_bytes()).hexdigest(),
            "metrics": dict(
                zip(
                    (
                        "launch_angle_deg",
                        "horizontal_deg",
                        "club_path_deg",
                        "attack_angle_deg",
                    ),
                    values,
                    strict=True,
                )
            ),
        }
    pair["iq8"]["ball_speed_mph"] = 110.0
    manifest.write_text(json.dumps(payload), encoding="utf-8")

    def fake_estimators(_raw, _calibration, capture, _runtime):
        candidate = capture["ball_speed_mph"] == 110.0
        return {
            "ball": {
                "status": "accepted",
                "accepted": True,
                "launch_angle_deg": 18.25 if candidate else 18.0,
                "horizontal_status": "accepted",
                "horizontal_deg": 1.0,
            },
            "club": {
                "status": "accepted",
                "accepted": True,
                "path_deg": 2.1 if candidate else 2.0,
                "attack_angle_status": "accepted",
                "candidate_attack_angle_deg": -3.0,
            },
        }

    monkeypatch.setattr(qualification, "_run_estimators", fake_estimators)
    monkeypatch.setattr(
        qualification,
        "_repository_identity",
        lambda _root: {"source_content_manifest_sha256": "f" * 64},
    )
    report = qualification.build_qualification_report(
        manifest,
        calibration_path=ROOT / "config/iwr6843_calibration_reference.json",
        iq16_config_path=iq16_config,
        iq8_config_path=iq8_config,
        tee_range_m=1.575,
        net_range_m=4.064,
        repo_root=ROOT,
    )

    estimator_comparison = report["pairs"][0]["comparison"]["estimators"]
    assert estimator_comparison["method"] == "independent_error_to_each_event_reference"
    assert "metric_deltas_iq8_minus_iq16" not in estimator_comparison
    launch = estimator_comparison["metrics"]["launch_angle_deg"]
    assert launch["iq16"]["signed_error"] == pytest.approx(0.5)
    assert launch["iq8"]["signed_error"] == pytest.approx(0.25)
    aggregate = report["aggregate"]["reference_metric_parity"]["launch_angle_deg"]
    assert aggregate["declared_pairs"] == 1
    assert aggregate["iq16_error_to_reference"]["mae"] == pytest.approx(0.5)
    assert aggregate["iq8_error_to_reference"]["mae"] == pytest.approx(0.25)


def test_reference_aggregate_scopes_availability_and_status_denominators():
    def capture(reference, value, status):
        return {
            "estimators": {
                "ball": {
                    "launch_angle_deg": value,
                    "horizontal_deg": value,
                    "status": status,
                    "horizontal_status": status,
                },
                "club": {
                    "path_deg": value,
                    "candidate_attack_angle_deg": value,
                    "status": status,
                    "attack_angle_status": status,
                },
            },
            "reference": {"metrics": reference},
        }

    def pair(reference, value, statuses):
        metrics = qualification._reference_metrics(
            capture(reference, value, statuses[0]), capture(reference, value, statuses[1])
        )
        return {"comparison": {"estimators": {"metrics": metrics}}}

    aggregate = qualification._metric_aggregate(
        [
            pair({"launch_angle_deg": 18.0}, None, ("rejected", "rejected")),
            pair({"horizontal_deg": 1.0}, 1.0, (None, "accepted")),
        ],
        reference=True,
    )
    launch, horizontal, attack = (
        aggregate[name] for name in ("launch_angle_deg", "horizontal_deg", "attack_angle_deg")
    )
    assert (launch["declared_pairs"], launch["iq16_available_count"]) == (1, 0)
    assert (launch["status_comparable_count"], launch["status_agreement_rate"]) == (1, 1.0)
    assert (
        horizontal["status_comparable_count"] == 0 and horizontal["status_agreement_rate"] is None
    )
    assert horizontal["both_reference_errors_rate"] == 1.0
    assert attack["declared_pairs"] == attack["iq16_available_count"] == 0
    assert attack["iq16_availability_rate"] is None


def test_cli_writes_deterministic_incomplete_evidence_and_returns_nonzero(tmp_path, monkeypatch):
    output = tmp_path / "rejected.json"
    monkeypatch.setattr(cli, "tx_order_from_config", lambda _path: "normal")
    monkeypatch.setattr(
        cli,
        "build_qualification_report",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError("bad match basis")),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "qualify_iq8.py",
            "--manifest",
            str(tmp_path / "manifest.json"),
            "--out",
            str(output),
            "--tee-m",
            "1.575",
        ],
    )

    assert cli.main() == 2
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["qualification"]["evidence_status"] == "incomplete"
    assert report["qualification"]["hardware_qualified"] is False
    assert report["failure"] == {
        "code": "input_contract_rejected",
        "exception_type": "ValueError",
    }
    assert report == qualification.build_incomplete_report(
        "input_contract_rejected", ValueError("different local message")
    )


def test_cli_refuses_to_replace_an_existing_output(tmp_path, monkeypatch):
    output = tmp_path / "existing.json"
    output.write_text("preserve me\n", encoding="utf-8")
    monkeypatch.setattr(cli, "tx_order_from_config", lambda _path: "normal")
    monkeypatch.setattr(
        cli,
        "build_qualification_report",
        lambda *_args, **_kwargs: {
            "aggregate": {"compared_pairs": 1, "declared_pairs": 1},
            "qualification": {
                "status": "not_hardware_qualified",
                "evidence_status": "complete",
            },
        },
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "qualify_iq8.py",
            "--manifest",
            str(tmp_path / "manifest.json"),
            "--out",
            str(output),
            "--tee-m",
            "1.575",
        ],
    )

    assert cli.main() == 3
    assert output.read_text(encoding="utf-8") == "preserve me\n"


# --- final review M4: a v8 dump's trailer is not sample payload ---------------------------


def _v8_evidence(n_frames: int) -> dict:
    return {
        "capture_evidence": {
            "tick_hz": 200_000_000,
            "request_tick": 1_000_000,
            "request_seq": 100,
            "freeze_tick": 3_000_000,
            "stop_tick": 4_000_000,
            "header_tick": 4_200_000,
            "hwa_missed_total": 0,
            "pre_frames": 2,
            "post_frames": n_frames - 2,
            "flags": 0,
        },
        "frame_evidence": [
            {
                "seq": 100 + i,
                "start_tick": 600_000 * i,
                "done_tick": 600_000 * i + 340_000,
                "iq8_overflow": None,
                "iq8_max_abs": None,
                "associated": True,
                "iq8_scanned": False,
            }
            for i in range(n_frames)
        ],
        "dump_trailer": {"payload_end_tick": 5_000_000},
    }


@pytest.mark.parametrize(
    ("sample_fmt", "bytes_per_complex"),
    [(SAMPLE_RANGE_FFT_IQ16_VARIABLE_TIMED, 4), (SAMPLE_RANGE_FFT_IQ8_VARIABLE_TIMED, 2)],
)
def test_a_v8_dumps_sample_payload_bytes_exclude_the_trailer(sample_fmt, bytes_per_complex):
    cube = np.ones((4, 6, 4, 5), dtype=complex)
    raw = pack_dump(
        cube,
        n_tx=3,
        version=12,
        frame_period_us=3000,
        sample_fmt=sample_fmt,
        range_bin_starts=[20] * 4,
        range_bin_counts=[5] * 4,
        frame_time_offsets_us=[3000 * i for i in range(4)],
        temperature_report={key: 40 for key in TEMP_REPORT_KEYS},
        **_v8_evidence(4),
    )
    metadata, _cube = parse_dump(raw)

    transport = qualification._capture_transport(raw, metadata, 1_041_667)

    assert transport["sample_payload_bytes"] == cube.size * bytes_per_complex
    assert transport["trailer_bytes"] == 8
    assert (
        transport["header_bytes"]
        + transport["frame_metadata_bytes"]
        + transport["sample_payload_bytes"]
        + transport["trailer_bytes"]
        == transport["dump_bytes"]
        == len(raw)
    )


def test_a_v7_dump_has_no_trailer_bytes_through_capture_transport():
    """A dump before version 12 has no trailer: 0 B is its real size, not a fill-in."""
    cube = np.ones((4, 6, 4, 5), dtype=complex)
    raw = pack_dump(
        cube,
        n_tx=3,
        version=7,
        frame_period_us=3000,
        sample_fmt=SAMPLE_RANGE_FFT_IQ16_VARIABLE_TIMED,
        range_bin_starts=[20] * 4,
        range_bin_counts=[5] * 4,
        frame_time_offsets_us=[3000 * i for i in range(4)],
        temperature_report={key: 40 for key in TEMP_REPORT_KEYS},
    )
    metadata, _cube = parse_dump(raw)

    transport = qualification._capture_transport(raw, metadata, 1_041_667)

    assert transport["trailer_bytes"] == 0
    assert transport["sample_payload_bytes"] == cube.size * 4


def test_capture_transport_reads_a_size_key_stored_as_none_as_absent():
    """A metadata dict that stores an absent part's size as None (not parse_dump's own
    shape, which stores 0) still sizes the dump instead of raising TypeError."""
    cube = np.ones((2, 6, 4, 5), dtype=complex)
    raw = pack_dump(
        cube,
        n_tx=3,
        version=6,
        frame_period_us=3000,
        sample_fmt=SAMPLE_RANGE_FFT_IQ16_VARIABLE_TIMED,
        range_bin_starts=[20] * 2,
        range_bin_counts=[5] * 2,
        frame_time_offsets_us=[0, 3000],
    )
    metadata, _cube = parse_dump(raw)
    metadata["trailer_nbytes"] = None

    transport = qualification._capture_transport(raw, metadata, 1_041_667)

    assert transport["trailer_bytes"] == 0
    assert transport["sample_payload_bytes"] == cube.size * 4
