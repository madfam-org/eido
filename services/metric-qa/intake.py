"""Minimum evidence intake and calibrated rigid registration for local metric QA."""

import hashlib
import json
import re
from datetime import date
from pathlib import Path

import numpy as np
import trimesh

MAX_BYTES = 128 * 1024**2
MAX_POINTS = 2_000_000
HEX = re.compile(r"[0-9a-f]{64}")
ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}")
METHODS = {"structured-light", "fused-depth", "scaled-photogrammetry"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    if not path.is_file() or not 0 < path.stat().st_size <= 2 * 1024**2:
        raise ValueError("Evidence manifest exceeds 2 MiB")
    data = path.read_bytes()
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError("Evidence manifest must be a JSON object")
    return value, digest(data)


def assert_keys(value, required, name, optional=()):
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    missing = set(required) - value.keys()
    extra = value.keys() - set(required) - set(optional)
    if missing or extra:
        raise ValueError(
            f"{name} has missing fields {sorted(missing)} and unknown fields {sorted(extra)}"
        )


def identifier(value, name):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError(f"{name} requires an opaque identifier")
    return value


def number(value, name, lower=0, upper=100_000_000):
    if type(value) not in (int, float) or not lower <= value <= upper:
        raise ValueError(
            f"{name} must be a finite number between {lower:g} and {upper:g}"
        )
    return value


def point(value, name):
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{name} must contain three coordinates")
    return [number(x, name, -100_000_000, 100_000_000) for x in value]


def _read_artifact(path, expected):
    if not isinstance(expected, str) or not HEX.fullmatch(expected):
        raise ValueError("Artifact needs its lowercase SHA-256")
    if not path.is_file() or not 0 < path.stat().st_size <= MAX_BYTES:
        raise ValueError(
            "Artifact must be a non-empty local file no larger than 128 MiB"
        )
    data = path.read_bytes()
    if digest(data) != expected:
        raise ValueError("Artifact SHA-256 does not match")
    return data


def load_mesh(path, geometry_hash):
    import io

    if path.suffix.lower() != ".stl":
        raise ValueError(
            "Nominal geometry needs a deterministically exported millimetre STL"
        )
    data = _read_artifact(path, geometry_hash)
    mesh = trimesh.load_mesh(io.BytesIO(data), file_type="stl", process=False)
    if not isinstance(mesh, trimesh.Trimesh) or not 1 <= len(mesh.faces) <= 500_000:
        raise ValueError("STL must contain between 1 and 500,000 triangles")
    if not np.isfinite(mesh.vertices).all() or mesh.area <= 0:
        raise ValueError("STL lacks finite nominal surfaces")
    return mesh


def _cloud_file(base, artifact):
    import io

    assert_keys(artifact, ("path", "sha256", "units", "method"), "cloud")
    path = artifact["path"]
    if (
        not isinstance(path, str)
        or not path
        or Path(path).is_absolute()
        or "\\" in path
    ):
        raise ValueError("Cloud path must be relative to its capture manifest")
    candidate = (base / path).resolve()
    if not candidate.is_relative_to(base):
        raise ValueError("Cloud file is outside its evidence directory")
    data = _read_artifact(candidate, artifact["sha256"])
    method = artifact["method"]
    if method not in METHODS:
        raise ValueError(
            "Cloud needs a supported metric method. Splat centers are visual evidence only."
        )
    unit = artifact["units"]
    if unit not in {"mm", "m"}:
        raise ValueError("Cloud must declare mm or m")
    ext = candidate.suffix.lower()
    if ext == ".npy":
        stream = io.BytesIO(data)
        version = np.lib.format.read_magic(stream)
        if version == (1, 0):
            shape, _, dtype = np.lib.format.read_array_header_1_0(stream)
        elif version == (2, 0):
            shape, _, dtype = np.lib.format.read_array_header_2_0(stream)
        else:
            raise ValueError("Cloud NPY needs format 1.0 or 2.0")
        if (
            len(shape) != 2
            or shape[1] != 3
            or not 3 <= shape[0] <= MAX_POINTS
            or dtype.kind not in "iuf"
            or len(data) - stream.tell() != shape[0] * 3 * dtype.itemsize
        ):
            raise ValueError(
                "Cloud NPY shape, numeric type or byte length does not match"
            )
        points = np.load(io.BytesIO(data), allow_pickle=False)
    elif ext == ".csv":
        stream = io.BytesIO(data)
        if stream.readline().rstrip() != f"x_{unit},y_{unit},z_{unit}".encode():
            raise ValueError("CSV cloud needs the unit-specific x,y,z header")
        points = np.loadtxt(stream, delimiter=",", ndmin=2)
    elif ext == ".ply":
        if (
            b"property float opacity" in data[:65536]
            or b"property float f_dc_0" in data[:65536]
        ):
            raise ValueError("Gaussian parameters are visual evidence only")
        cloud = trimesh.load(io.BytesIO(data), file_type="ply", process=False)
        if not isinstance(cloud, trimesh.points.PointCloud):
            raise ValueError("PLY must contain measured vertices without faces")
        points = cloud.vertices
    else:
        raise ValueError("Cloud must be NPY, CSV or point-only PLY")
    if (
        not isinstance(points, np.ndarray)
        or points.ndim != 2
        or points.shape[1] != 3
        or not 3 <= len(points) <= MAX_POINTS
        or points.dtype.kind not in "iuf"
        or not np.isfinite(points).all()
    ):
        raise ValueError("Cloud needs 3 to 2,000,000 finite XYZ rows")
    points_mm = points.astype(np.float64) * (1000 if unit == "m" else 1)
    if np.max(np.abs(points_mm)) > 100_000_000:
        raise ValueError("Cloud coordinates exceed the local metrology frame")
    return points_mm


def target_map(value, name):
    if not isinstance(value, dict):
        raise ValueError(
            f"{name} must map fixture target IDs to XYZ positions in millimetres"
        )
    return {identifier(key, name): point(xyz, name) for key, xyz in value.items()}


def _rank(points):
    centered = points - points.mean(axis=0)
    return np.linalg.matrix_rank(centered, tol=1e-6)


def register(profile, capture_targets, cloud):
    fit_ids = sorted(profile["fit_targets_mm"])
    check_ids = sorted(profile["check_targets_mm"])
    if set(capture_targets) != {*fit_ids, *check_ids}:
        raise ValueError("Measured targets must match the fixed fit and holdout sets")
    source = np.array([capture_targets[key] for key in fit_ids])
    nominal = np.array([profile["fit_targets_mm"][key] for key in fit_ids])
    source_center, nominal_center = source.mean(axis=0), nominal.mean(axis=0)
    observed_check = np.array([capture_targets[key] for key in check_ids])
    nominal_check = np.array([profile["check_targets_mm"][key] for key in check_ids])
    if (
        _rank(source) < 3
        or _rank(nominal) < 3
        or _rank(observed_check) < 2
        or _rank(nominal_check) < 2
    ):
        raise ValueError(
            "Fit targets must span 3D and independent holdouts must be non-collinear"
        )
    left, _, right = np.linalg.svd(
        (source - source_center).T @ (nominal - nominal_center)
    )
    rotation = left @ right
    if np.linalg.det(rotation) < 0:
        raise ValueError(
            "Fit targets imply a reflection. Verify handedness and target identities."
        )

    def registered(points):
        return (points - source_center) @ rotation + nominal_center

    fit_residual = float(np.linalg.norm(registered(source) - nominal, axis=1).max())
    holdout_residual = float(
        np.linalg.norm(registered(observed_check) - nominal_check, axis=1).max()
    )
    error_pct = 0.0
    for check in profile["scale_checks"]:
        first, second = (
            np.array(capture_targets[check[key]]) for key in ("first", "second")
        )
        actual = np.linalg.norm(first - second)
        error_pct = max(error_pct, 100 * abs(actual / check["distance_mm"] - 1))
    if max(fit_residual, holdout_residual) > profile["max_registration_mm"]:
        raise ValueError(
            f"Fit or holdout target residual is above {profile['max_registration_mm']:g} mm"
        )
    if error_pct > profile["max_scale_error_pct"]:
        raise ValueError(f"Independent length differs by {error_pct:.3f}%")
    transform = np.eye(4)
    transform[:3, :3] = rotation.T
    transform[:3, 3] = nominal_center - source_center @ rotation
    return registered(cloud), {
        "fit_max_mm": fit_residual,
        "holdout_max_mm": holdout_residual,
        "scale_max_error_pct": float(error_pct),
        "nominal_fit_center_mm": nominal_center.tolist(),
        "capture_to_cad_4x4_mm": transform.tolist(),
    }


def _calibration(capture):
    calibration = capture["calibration"]
    assert_keys(
        calibration,
        ("receipt_id", "valid_through", "expanded_uncertainty_mm"),
        "calibration",
    )
    identifier(calibration["receipt_id"], "calibration receipt")
    try:
        expiry = date.fromisoformat(calibration["valid_through"])
        captured = date.fromisoformat(capture["capture_date"])
    except (TypeError, ValueError) as error:
        raise ValueError("Calibration and capture dates require ISO dates") from error
    if (
        captured.isoformat() != capture["capture_date"]
        or expiry.isoformat() != calibration["valid_through"]
    ):
        raise ValueError("Calibration and capture dates require YYYY-MM-DD")
    if captured > expiry:
        raise ValueError("Calibration had expired at the recorded capture date")
    return number(
        calibration["expanded_uncertainty_mm"], "capture expanded uncertainty", 0.000001
    )


def load_capture(path, profile):
    raw, sha256 = read_json(path)
    assert_keys(
        raw,
        (
            "schema",
            "capture_id",
            "setup_id",
            "fixture_id",
            "pose_id",
            "capture_date",
            "classification",
            "cloud",
            "calibration",
            "targets_mm",
            "contact",
        ),
        "capture",
        ("visual_sha256",),
    )
    if (
        raw["schema"] != "eido.metric-qa.capture.v1"
        or raw["fixture_id"] != profile["fixture_id"]
        or raw["pose_id"] != profile["pose_id"]
        or raw["classification"] != profile["classification"]
    ):
        raise ValueError(
            "Capture schema, fixture, pose or evidence class does not match"
        )
    for name in ("capture_id", "setup_id"):
        identifier(raw[name], name)
    if "visual_sha256" in raw and (
        not isinstance(raw["visual_sha256"], str)
        or not HEX.fullmatch(raw["visual_sha256"])
    ):
        raise ValueError("Visual reference needs its SHA-256")
    sensor_u = _calibration(raw)
    cloud = _cloud_file(path.resolve().parent, raw["cloud"])
    targets = target_map(raw["targets_mm"], "capture targets")
    aligned, registration = register(profile, targets, cloud)
    contact = raw["contact"]
    if not isinstance(contact, dict):
        raise ValueError("Contact measurements must be keyed by region ID")
    contact_regions = {
        item["id"] for item in profile["regions"] if item["feature_kind"] == "contact"
    }
    if contact.keys() - contact_regions:
        raise ValueError("Capture contains undeclared contact measurements")
    for item in contact.values():
        assert_keys(
            item,
            ("value_mm", "expanded_uncertainty_mm", "receipt_id"),
            "contact measure",
        )
        number(item["value_mm"], "contact measure")
        number(
            item["expanded_uncertainty_mm"], "contact expanded uncertainty", 0.000001
        )
        identifier(item["receipt_id"], "contact measurement receipt")
    return {
        "manifest_sha256": sha256,
        "cloud_sha256": raw["cloud"]["sha256"],
        "capture_id": raw["capture_id"],
        "setup_id": raw["setup_id"],
        "point_count": len(aligned),
        "sensor_u_mm": sensor_u,
        "registration": registration,
        "points": aligned,
        "contact": contact,
        "method": raw["cloud"]["method"],
        "calibration_receipt_id": raw["calibration"]["receipt_id"],
        **({"visual_sha256": raw["visual_sha256"]} if "visual_sha256" in raw else {}),
    }
