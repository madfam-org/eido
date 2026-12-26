import hashlib
import importlib.util
import io
import json
import stat
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

MODULE_PATH = Path(__file__).resolve().parents[1] / "depth_fusion.py"
SPEC = importlib.util.spec_from_file_location("depth_fusion", MODULE_PATH)
depth_fusion = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(depth_fusion)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def record(path, root):
    return {"path": path.relative_to(root).as_posix(), "sha256": sha256(path)}


def save_raster(root, name, data):
    path = root / name
    np.save(path, data, allow_pickle=False)
    return record(path, root)


@pytest.fixture
def bundle(tmp_path):
    root = tmp_path / "input"
    root.mkdir()
    manifest = {
        "format": depth_fusion.FORMAT,
        "frames": [
            {
                "id": "frame-a",
                "depth": save_raster(
                    root, "a.npy", np.array([[1000, 1200, 0], [np.nan, 1300, 5001]])
                ),
                "depth_unit": "mm",
                "depth_range_mm": [1000, 5000],
                "intrinsics": {"fx": 100, "fy": 200, "cx": 0, "cy": 0},
                "camera_to_capture_mm": np.eye(4).tolist(),
                "mask": save_raster(
                    root,
                    "keep-a.npy",
                    np.array([[True, True, True], [True, False, True]]),
                ),
            },
            {
                "id": "frame-b",
                "depth": save_raster(
                    root,
                    "b.npy",
                    np.asfortranarray(
                        np.array([[1.0, -2.0], [1.5, np.inf]], dtype=">f8")
                    ),
                ),
                "depth_unit": "m",
                "depth_range_mm": [1000, 1500],
                "intrinsics": {"fx": 100, "fy": 200, "cx": 0.5, "cy": 0},
                "camera_to_capture_mm": [
                    [0, -1, 0, 42],
                    [1, 0, 0, 15],
                    [0, 0, 1, -50],
                    [0, 0, 0, 1],
                ],
            },
        ],
    }
    manifest_path = root / "frames.json"

    def write():
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        return manifest_path

    return root, manifest, write


def test_projection_receipt_and_order(bundle, tmp_path):
    _, manifest, write = bundle
    path = write()
    output = tmp_path / "cloud.npy"
    report = depth_fusion.fuse(path, output)
    cloud = np.load(output, allow_pickle=False)
    np.testing.assert_allclose(
        cloud, [[0, 0, 1000], [12, 0, 1200], [42, 10, 950], [34.5, 7.5, 1450]]
    )
    assert cloud.dtype.str == "<f8"
    assert report["columns"] == ["x_mm", "y_mm", "z_mm"]
    assert report["output_points"] == 4
    assert report["manifest_sha256"] == sha256(path)
    assert report["output_sha256"] == sha256(output)
    assert report["frames"][0] == {
        "id": "frame-a",
        "depth_sha256": manifest["frames"][0]["depth"]["sha256"],
        "mask_sha256": manifest["frames"][0]["mask"]["sha256"],
        "depth_unit": "mm",
        "raster_pixels": 6,
        "invalid_depth_pixels": 2,
        "outside_depth_range_pixels": 1,
        "excluded_by_mask_pixels": 1,
        "output_points": 2,
    }
    assert report["frames"][1]["invalid_depth_pixels"] == 2
    assert report["frames"][1]["mask_sha256"] is None
    assert stat.S_IMODE(output.stat().st_mode) == 0o600

    second_output = tmp_path / "cloud-again.npy"
    assert depth_fusion.fuse(path, second_output) == report
    assert second_output.read_bytes() == output.read_bytes()


@pytest.mark.parametrize(
    "bad_row",
    [
        [2, 0, 0, 0],
        [-1, 0, 0, 0],
        [1, 0.2, 0, 0],
        [float("nan"), 0, 0, 0],
    ],
)
def test_rejects_non_rigid_or_nonfinite_camera_poses(bundle, tmp_path, bad_row):
    _, manifest, write = bundle
    manifest["frames"][0]["camera_to_capture_mm"][0] = bad_row
    output = tmp_path / "cloud.npy"
    with pytest.raises(ValueError, match="rigid|finite"):
        depth_fusion.fuse(write(), output)
    assert not output.exists()


@pytest.mark.parametrize(
    "case", ["traversal", "absolute", "symlink", "symlink-dir", "absent", "digest"]
)
def test_rejects_unpinned_or_unconfined_artifacts(bundle, tmp_path, case):
    root, manifest, write = bundle
    outside = tmp_path / "elsewhere.npy"
    np.save(outside, np.array([[1000]]))
    artifact = {
        "path": "elsewhere.npy",
        "sha256": sha256(outside),
    }
    match = "without traversal|accessible local file|SHA-256 mismatch"
    if case == "traversal":
        artifact["path"] = "../elsewhere.npy"
    elif case == "absolute":
        artifact["path"] = str(outside)
    elif case == "symlink":
        (root / "elsewhere.npy").symlink_to(outside)
    elif case == "symlink-dir":
        (root / "external").symlink_to(tmp_path, target_is_directory=True)
        artifact["path"] = "external/elsewhere.npy"
    elif case == "digest":
        artifact["path"] = "a.npy"
    manifest["frames"][0]["depth"] = artifact
    output = tmp_path / "cloud.npy"
    with pytest.raises(ValueError, match=match):
        depth_fusion.fuse(write(), output)
    assert not output.exists()


def test_reports_missing_depth_frames_and_missing_observations(bundle, tmp_path):
    _, manifest, write = bundle
    original = manifest["frames"]
    manifest["frames"] = original[:1]
    output = tmp_path / "cloud.npy"
    with pytest.raises(ValueError, match="between 2"):
        depth_fusion.fuse(write(), output)
    manifest["frames"] = original
    original[1]["depth_range_mm"] = [4, 5]
    with pytest.raises(ValueError, match="at least two depth frames must contribute"):
        depth_fusion.fuse(write(), output)
    assert not output.exists()


@pytest.mark.parametrize(
    ("mask", "match"),
    [
        (np.ones((2, 3), dtype=np.uint8), "Boolean raster"),
        (np.ones((2, 2), dtype=np.bool_), "match the depth raster shape"),
    ],
)
def test_rejects_wrong_mask_format(bundle, tmp_path, mask, match):
    root, manifest, write = bundle
    manifest["frames"][0]["mask"] = save_raster(root, "wrong-mask.npy", mask)
    with pytest.raises(ValueError, match=match):
        depth_fusion.fuse(write(), tmp_path / "cloud.npy")


def test_truncated_or_oversized_npy_header_never_allocates_an_array(bundle, tmp_path):
    root, manifest, write = bundle
    for shape, message in [((2, 3), "body size"), ((2, 10**8), "pixel limit")]:
        data = io.BytesIO()
        np.lib.format.write_array_header_1_0(
            data, {"descr": "<f8", "fortran_order": False, "shape": shape}
        )
        path = root / "header-only.npy"
        path.write_bytes(data.getvalue())
        manifest["frames"][0]["depth"] = record(path, root)
        with pytest.raises(ValueError, match=message):
            depth_fusion.fuse(write(), tmp_path / "cloud.npy")


def test_cli_refuses_to_replace_existing_cloud(bundle, tmp_path):
    _, _, write = bundle
    output = tmp_path / "cloud.npy"
    command = [sys.executable, str(MODULE_PATH), str(write()), str(output)]
    first = subprocess.run(command, capture_output=True, text=True, check=True)
    assert json.loads(first.stdout)["output_sha256"] == sha256(output)
    original = output.read_bytes()
    listing = set(tmp_path.iterdir())
    second = subprocess.run(command, capture_output=True, text=True, check=False)
    assert second.returncode == 2
    assert "output already exists" in second.stderr
    assert output.read_bytes() == original
    assert set(tmp_path.iterdir()) == listing
