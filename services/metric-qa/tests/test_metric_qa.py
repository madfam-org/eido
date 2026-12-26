import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest
import trimesh

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from depth_fusion import fuse
from intake import digest
from metric_qa import assess, write_report


def write(path, document):
    path.write_text(json.dumps(document))
    return path


@pytest.fixture
def inspection(tmp_path):
    mesh = tmp_path / "example.stl"
    trimesh.creation.box([30, 30, 20]).export(mesh)
    profile = {
        "schema": "eido.metric-qa.profile.v1",
        "fixture_id": "box",
        "pose_id": "closed",
        "classification": "synthetic",
        "approval_ref": "test-only",
        "geometry_sha256": digest(mesh.read_bytes()),
        "cad_tessellation_u_mm": 0.02,
        "fit_targets_mm": {
            "f1": [20, 20, 0],
            "f2": [30, 20, 0],
            "f3": [20, 30, 0],
            "f4": [20, 20, 15],
        },
        "check_targets_mm": {
            "c1": [-20, 20, 0],
            "c2": [-30, 20, 0],
            "c3": [-20, 35, 0],
        },
        "scale_checks": [
            {
                "first": "c1",
                "second": "c2",
                "distance_mm": 10,
                "reference_id": "gauge-a",
            },
            {
                "first": "c1",
                "second": "c3",
                "distance_mm": 15,
                "reference_id": "gauge-b",
            },
        ],
        "max_registration_mm": 0.1,
        "max_scale_error_pct": 0.1,
        "required_captures": 2,
        "regions": [
            {
                "id": "top",
                "feature_kind": "surface",
                "bounds_mm": {"min": [-10, -10, 4], "max": [10, 10, 16]},
                "sample_spacing_mm": 2,
                "coverage_radius_mm": 4,
                "min_coverage": 0.98,
                "min_points": 100,
                "tolerance_mm": 1,
                "max_u_mm": 0.15,
                "max_repeatability_mm": 0.15,
            },
            {
                "id": "glass-edge",
                "feature_kind": "contact",
                "nominal_mm": 3,
                "tolerance_mm": 0.2,
                "max_u_mm": 0.1,
                "max_repeatability_mm": 0.15,
            },
        ],
    }
    profile_path = write(tmp_path / "profile.json", profile)

    def capture(i, offset=0, missing=False, shifted_holdout=False, narrow=False):
        xy = np.stack(
            np.meshgrid(
                np.linspace(-9.95, 9.95, 33) + 0.005 * i, np.linspace(-9.95, 9.95, 33)
            ),
            axis=-1,
        ).reshape(-1, 2)
        if narrow:
            xy = xy[xy[:, 0] < -6]
        cloud = tmp_path / f"cloud-{i}.npy"
        np.save(
            cloud, np.column_stack((xy, np.full(len(xy), 10 + offset))) + [10, 20, 30]
        )
        targets = {
            key: (np.asarray(point) + np.array([10, 20, 30])).tolist()
            for key, point in {
                **profile["fit_targets_mm"],
                **profile["check_targets_mm"],
            }.items()
        }
        if shifted_holdout:
            targets["c3"][2] += 3
        payload = {
            "schema": "eido.metric-qa.capture.v1",
            "capture_id": f"scan-{i}",
            "setup_id": f"setup-{i}",
            "fixture_id": "box",
            "pose_id": "closed",
            "classification": "synthetic",
            "capture_date": "2026-10-20",
            "cloud": {
                "path": cloud.name,
                "sha256": digest(cloud.read_bytes()),
                "units": "mm",
                "method": "structured-light",
            },
            "calibration": {
                "receipt_id": "test-calibration",
                "valid_through": "2026-12-31",
                "expanded_uncertainty_mm": 0.05,
            },
            "targets_mm": targets,
            "contact": {}
            if missing
            else {
                "glass-edge": {
                    "value_mm": 3.01,
                    "expanded_uncertainty_mm": 0.02,
                    "receipt_id": f"caliper-{i}",
                }
            },
        }
        return write(tmp_path / f"capture-{i}.json", payload)

    return profile_path, mesh, capture


def test_guard_banded_fit_and_report_is_deterministic(inspection):
    profile, mesh, capture = inspection
    captures = [capture(1), capture(2, 0.01)]
    report = assess(profile, mesh, captures)
    assert report == assess(profile, mesh, captures)
    assert report["status"] == "pass"
    assert report["confidence"] == "insufficient"
    assert report["regions"][0]["minimum_coverage"] >= 0.98
    assert report["regions"][1]["minimum_coverage"] is None


def test_calibrated_depth_fusion_feeds_both_inspection_captures(inspection):
    profile, mesh, capture = inspection
    cloud_manifests = []
    for setup in (1, 2):
        source = capture(setup)
        root = source.parent
        frames = []
        for frame_index in (0, 1):
            depth = root / f"depth-{setup}-{frame_index}.npy"
            np.save(depth, np.full((31, 31), 1000, dtype=np.uint16))
            transform = np.eye(4)
            transform[:3, 3] = [10 + setup * 0.01 + frame_index / 8, 20, -960]
            frames.append(
                {
                    "id": f"frame-{frame_index}",
                    "depth": {"path": depth.name, "sha256": digest(depth.read_bytes())},
                    "depth_unit": "mm",
                    "depth_range_mm": [900, 1100],
                    "intrinsics": {"fx": 1500, "fy": 1500, "cx": 15, "cy": 15},
                    "camera_to_capture_mm": transform.tolist(),
                }
            )
        input_path = write(
            root / f"fusion-{setup}.json",
            {"format": "eido.metric-depth-frames/1", "frames": frames},
        )
        cloud = root / f"fused-{setup}.npy"
        fuse(input_path, cloud)
        raw = json.loads(source.read_text())
        raw["cloud"] = {
            "path": cloud.name,
            "sha256": digest(cloud.read_bytes()),
            "method": "fused-depth",
            "units": "mm",
        }
        cloud_manifests.append(write(source, raw))
    result = assess(profile, mesh, cloud_manifests)
    assert result["status"] == "pass"
    assert result["confidence"] == "insufficient"
    assert [capture["point_count"] for capture in result["captures"]] == [1922, 1922]
    assert all(capture["method"] == "fused-depth" for capture in result["captures"])


def test_two_repeat_offsets_confirm_failure(inspection):
    profile, mesh, capture = inspection
    report = assess(profile, mesh, [capture(1, 2), capture(2, 2)])
    assert report["status"] == "fail"
    assert report["regions"][0]["p95_mm"] == pytest.approx(2)


def test_borderline_and_nonrepeatable_results_are_inconclusive(inspection):
    profile, mesh, capture = inspection
    for a, b in ((0.96, 0.96), (0.1, 0.4)):
        report = assess(profile, mesh, [capture(1, a), capture(2, b)])
        assert report["status"] == "inconclusive"


@pytest.mark.parametrize(
    "mode", ("sparse", "glass", "holdout", "duplicate", "unknown-scale")
)
def test_incomplete_evidence_never_passes(inspection, mode):
    profile, mesh, capture = inspection
    first = capture(1)
    second = capture(
        2,
        narrow=mode == "sparse",
        missing=mode == "glass",
        shifted_holdout=mode == "holdout",
    )
    if mode == "unknown-scale":
        payload = json.loads(second.read_text())
        payload["cloud"]["units"] = "unknown"
        write(second, payload)
    report = assess(profile, mesh, [first, first if mode == "duplicate" else second])
    assert report["status"] == "blocked"
    assert report["confidence"] == "insufficient"
    assert report["findings"]


def test_cli_refuses_overwriting_or_different_nominal(inspection):
    profile, mesh, capture = inspection
    output = mesh.with_suffix(".report.json")
    command = [
        sys.executable,
        str(Path(__file__).resolve().parents[1] / "metric_qa.py"),
        "--profile",
        str(profile),
        "--mesh",
        str(mesh),
        "--output",
        str(output),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 2
    assert json.loads(output.read_text())["status"] == "blocked"
    with pytest.raises(FileExistsError):
        write_report(output, {"different": True})
    mesh.write_bytes(b"wrong nominal")
    with pytest.raises(ValueError, match="SHA-256"):
        assess(profile, mesh, [capture(1), capture(2)])
