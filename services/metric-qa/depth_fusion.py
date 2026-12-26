"""Fuse local, calibrated depth rasters into a point cloud in the capture frame.

Run `python depth_fusion.py FRAMES.json OUTPUT.npy`. The JSON manifest has
`format: "eido.metric-depth-frames/1"` and a `frames` array with at least two
entries. Each frame has a unique `id`, a `depth` pair of relative `path` and
lowercase `sha256`, a `depth_unit` of `mm` or `m`, an inclusive
`depth_range_mm: [minimum, maximum]`, `intrinsics: {fx, fy, cx, cy}`, and a
`camera_to_capture_mm` 4 × 4 matrix. An optional `mask` has its own `path`
and `sha256` and identifies a same-size Boolean NPY raster (true keeps a
pixel). Raster paths are relative to the manifest directory and symlink-free.

The depth raster gives optical-axis z, with integer pixel coordinates and
rectified intrinsics in pixels. Camera x points right, y down, and z forward.
Transform translations are always in millimetres. Export preserves frame order
and row-major pixel order as an N × 3 little-endian float64 NPY array in
`x_mm, y_mm, z_mm` order. Fusion is concatenation of observations in the
same frame, without inference, meshing, filtering by proximity, or averaging.
The file is created privately without replacement, and stdout provides a JSON
receipt with manifest, input and output checksums and pixel counts.
"""

import argparse
import hashlib
import io
import json
import math
import os
import re
import stat
import tempfile
from pathlib import Path

import numpy as np

FORMAT = "eido.metric-depth-frames/1"
MAX_FRAMES = 64
MAX_FRAME_PIXELS = 3_000_000
MAX_TOTAL_PIXELS = 6_000_000
MAX_MANIFEST_BYTES = 256 * 1024
MAX_NPY_HEADER = 8192
MAX_NPY_BYTES = MAX_FRAME_PIXELS * 8 + MAX_NPY_HEADER + 16
POSE_TOLERANCE = 1e-8
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
FRAME_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("manifest contains a duplicate key")
        result[key] = value
    return result


def _number(value, label):
    if type(value) not in {int, float}:
        raise ValueError(f"{label} must be a finite number")
    try:
        converted = float(value)
    except OverflowError as exc:
        raise ValueError(f"{label} must be a finite number") from exc
    if not math.isfinite(converted):
        raise ValueError(f"{label} must be a finite number")
    return converted


def _regular_bytes(descriptor, limit, label):
    with os.fdopen(descriptor, "rb") as stream:
        properties = os.fstat(stream.fileno())
        if not stat.S_ISREG(properties.st_mode):
            raise ValueError(f"{label} must be a regular file")
        if properties.st_size > limit:
            raise ValueError(f"{label} exceeds the byte limit")
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"{label} exceeds the byte limit")
    return raw


def _read_manifest(path):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    raw = _regular_bytes(os.open(path, flags), MAX_MANIFEST_BYTES, "manifest")
    try:
        manifest = json.loads(raw, object_pairs_hook=_object)
    except (UnicodeError, RecursionError) as exc:
        raise ValueError("manifest must be local JSON within the parse limit") from exc
    if not isinstance(manifest, dict) or set(manifest) != {"format", "frames"}:
        raise ValueError("manifest must contain format and frames")
    if manifest["format"] != FORMAT:
        raise ValueError(f"manifest format must be {FORMAT}")
    frames = manifest["frames"]
    if not isinstance(frames, list) or not 2 <= len(frames) <= MAX_FRAMES:
        raise ValueError(f"manifest needs between 2 and {MAX_FRAMES} depth frames")
    return frames, hashlib.sha256(raw).hexdigest()


def _artifact_bytes(root, relative_path, label):
    if not isinstance(relative_path, str) or not relative_path or "\0" in relative_path:
        raise ValueError(f"{label}.path must be a relative .npy path")
    path = Path(relative_path)
    if path.is_absolute() or ".." in path.parts or path.suffix != ".npy":
        raise ValueError(f"{label}.path must be a relative .npy path without traversal")

    # Traverse directory descriptors so symlink substitution cannot move the read outside root.
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open(root, dir_flags)
    try:
        for component in path.parts[:-1]:
            next_descriptor = os.open(component, dir_flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = next_descriptor
        file_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        file_descriptor = os.open(path.name, file_flags, dir_fd=descriptor)
        return _regular_bytes(file_descriptor, MAX_NPY_BYTES, label)
    except OSError as exc:
        raise ValueError(
            f"{label} must be an accessible local file without symlinks"
        ) from exc
    finally:
        os.close(descriptor)


def _read_raster(root, artifact, label, *, mask=False):
    if not isinstance(artifact, dict) or set(artifact) != {"path", "sha256"}:
        raise ValueError(f"{label} must contain path and sha256")
    digest = artifact["sha256"]
    if not isinstance(digest, str) or not SHA256_PATTERN.fullmatch(digest):
        raise ValueError(f"{label}.sha256 must be a lowercase SHA-256 digest")
    raw = _artifact_bytes(root, artifact["path"], label)
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"{label} SHA-256 mismatch")

    # Validate shape, dtype and body length before creating a view over untrusted array bytes.
    stream = io.BytesIO(raw)
    try:
        version = np.lib.format.read_magic(stream)
        readers = {
            (1, 0): np.lib.format.read_array_header_1_0,
            (2, 0): np.lib.format.read_array_header_2_0,
        }
        if version not in readers:
            raise ValueError("unsupported NPY version")
        shape, fortran_order, dtype = readers[version](
            stream, max_header_size=MAX_NPY_HEADER
        )
    except (EOFError, TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be an NPY version 1 or 2 raster") from exc
    if (
        len(shape) != 2
        or any(type(size) is not int or size <= 0 for size in shape)
        or math.prod(shape) > MAX_FRAME_PIXELS
    ):
        raise ValueError(
            f"{label} must be a nonempty two-dimensional raster within the pixel limit"
        )
    if mask and dtype.kind != "b":
        raise ValueError(f"{label} must be a Boolean raster")
    if not mask and (dtype.kind not in "uif" or dtype.itemsize > 8):
        raise ValueError(
            f"{label} must use a real numeric raster dtype of up to 64 bits"
        )
    size = math.prod(shape)
    offset = stream.tell()
    if len(raw) - offset != size * dtype.itemsize:
        raise ValueError(f"{label} NPY body size does not match its header")
    order = "F" if fortran_order else "C"
    return np.frombuffer(raw, dtype=dtype, offset=offset, count=size).reshape(
        shape, order=order
    )


def _calibration(frame, frame_id):
    unit = frame["depth_unit"]
    if unit not in ("mm", "m"):
        raise ValueError(f"{frame_id}.depth_unit must be mm or m")
    scale = 1000 if unit == "m" else 1

    limits = frame["depth_range_mm"]
    if not isinstance(limits, list) or len(limits) != 2:
        raise ValueError(f"{frame_id}.depth_range_mm needs two positive bounds")
    lower, upper = (_number(value, f"{frame_id}.depth_range_mm") for value in limits)
    if not 0 < lower < upper:
        raise ValueError(f"{frame_id}.depth_range_mm requires 0 < minimum < maximum")

    camera = frame["intrinsics"]
    if not isinstance(camera, dict) or set(camera) != {"fx", "fy", "cx", "cy"}:
        raise ValueError(f"{frame_id}.intrinsics needs fx, fy, cx, cy")
    intrinsics = tuple(
        _number(camera[key], f"{frame_id}.{key}") for key in ("fx", "fy", "cx", "cy")
    )
    if min(intrinsics[:2]) <= 0:
        raise ValueError(f"{frame_id} focal lengths must be positive")

    rows = frame["camera_to_capture_mm"]
    if (
        not isinstance(rows, list)
        or len(rows) != 4
        or any(not isinstance(row, list) or len(row) != 4 for row in rows)
    ):
        raise ValueError(f"{frame_id}.camera_to_capture_mm must be a 4 × 4 matrix")
    pose = np.array(
        [
            [_number(value, f"{frame_id}.camera_to_capture_mm") for value in row]
            for row in rows
        ]
    )
    rotation = pose[:3, :3]
    if (
        not np.array_equal(pose[3], [0, 0, 0, 1])
        or np.max(np.abs(rotation)) > 1 + POSE_TOLERANCE
        or not np.allclose(
            rotation.T @ rotation, np.eye(3), atol=POSE_TOLERANCE, rtol=0
        )
        or not math.isclose(
            float(np.linalg.det(rotation)), 1, abs_tol=POSE_TOLERANCE, rel_tol=0
        )
    ):
        raise ValueError(
            f"{frame_id}.camera_to_capture_mm must be right-handed and rigid"
        )
    return scale, (lower, upper), intrinsics, pose


def _frame_points(frame, root, ids, pixel_budget):
    fields = {
        "id",
        "depth",
        "depth_unit",
        "depth_range_mm",
        "intrinsics",
        "camera_to_capture_mm",
    }
    if not isinstance(frame, dict) or not fields <= frame.keys() <= fields | {"mask"}:
        raise ValueError("frame fields do not match the depth manifest format")
    frame_id = frame["id"]
    if not isinstance(frame_id, str) or not FRAME_ID_PATTERN.fullmatch(frame_id):
        raise ValueError("frame id must be a short ASCII identifier")
    if frame_id in ids:
        raise ValueError("frame ids must be unique")
    ids.add(frame_id)
    scale, (lower, upper), (fx, fy, cx, cy), pose = _calibration(frame, frame_id)
    depth = _read_raster(root, frame["depth"], f"{frame_id}.depth")
    if depth.size > pixel_budget:
        raise ValueError("depth frames exceed the total pixel limit")

    valid = np.isfinite(depth) & (depth > 0)
    keep = valid & (depth >= lower / scale) & (depth <= upper / scale)
    in_range = int(np.count_nonzero(keep))
    mask_digest = None
    if "mask" in frame:
        mask = _read_raster(root, frame["mask"], f"{frame_id}.mask", mask=True)
        if mask.shape != depth.shape:
            raise ValueError(f"{frame_id}.mask must match the depth raster shape")
        keep &= mask
        mask_digest = frame["mask"]["sha256"]

    v, u = np.nonzero(keep)
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        z = depth[v, u].astype(np.float64) * scale
        cloud = np.empty((z.size, 3), dtype="<f8")
        x = (u - cx) / fx * z
        y = (v - cy) / fy * z
        for axis, coefficients in enumerate(pose[:3]):
            a, b, c, d = coefficients
            cloud[:, axis] = a * x + b * y + c * z + d
    if not np.isfinite(cloud).all():
        raise ValueError(f"{frame_id} produces non-finite capture coordinates")
    valid_count = int(np.count_nonzero(valid))
    return cloud, {
        "id": frame_id,
        "depth_sha256": frame["depth"]["sha256"],
        "depth_unit": frame["depth_unit"],
        "mask_sha256": mask_digest,
        "raster_pixels": depth.size,
        "invalid_depth_pixels": depth.size - valid_count,
        "outside_depth_range_pixels": valid_count - in_range,
        "excluded_by_mask_pixels": in_range - z.size,
        "output_points": z.size,
    }


def _write_cloud(output, points):
    if output.suffix != ".npy":
        raise ValueError("output must have a .npy extension")
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as scratch:
        temporary = Path(scratch.name)
        try:
            np.save(scratch, points, allow_pickle=False)
            scratch.flush()
            os.fsync(scratch.fileno())
            scratch.seek(0)
            digest = hashlib.file_digest(scratch, "sha256").hexdigest()
            try:
                os.link(temporary, output)
            except FileExistsError as exc:
                raise ValueError("output already exists") from exc
        finally:
            temporary.unlink()
    return digest


def fuse(manifest_path, output_path):
    """Write a capture-frame cloud and return its evidence receipt."""
    manifest_path = Path(manifest_path).resolve(strict=True)
    frames, manifest_digest = _read_manifest(manifest_path)
    points = []
    reports = []
    ids = set()
    remaining_pixels = MAX_TOTAL_PIXELS
    for frame in frames:
        cloud, report = _frame_points(
            frame, manifest_path.parent, ids, remaining_pixels
        )
        points.append(cloud)
        reports.append(report)
        remaining_pixels -= report["raster_pixels"]
    if sum(bool(len(cloud)) for cloud in points) < 2:
        raise ValueError("at least two depth frames must contribute retained points")

    cloud = np.concatenate(points).astype("<f8", copy=False)
    return {
        "format": "eido.metric-depth-fusion/1",
        "units": "mm",
        "columns": ["x_mm", "y_mm", "z_mm"],
        "method": "concatenated_rectified_optical_axis_depth",
        "manifest_sha256": manifest_digest,
        "output_sha256": _write_cloud(Path(output_path), cloud),
        "output_points": len(cloud),
        "frames": reports,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument(
        "manifest", type=Path, help="local eido.metric-depth-frames/1 JSON"
    )
    parser.add_argument("output", type=Path, help="new N × 3 float64 NPY point cloud")
    args = parser.parse_args(argv)
    try:
        receipt = fuse(args.manifest, args.output)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(receipt, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
