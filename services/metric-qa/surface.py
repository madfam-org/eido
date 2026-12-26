"""Absolute inspection distances and sampled area coverage in a fixed metric frame.

The caller supplies an AABB for each inspection window. This selects measured
points and clips the nominal triangles, including triangles that only cross the
window. Size the window for the expected departure range on both sides of the
nominal surface, and keep unrelated adjacent surfaces outside it.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh
from scipy.spatial import cKDTree

MAX_CLOUD_POINTS = 2_000_000
MAX_MESH_FACES = 1_000_000
MAX_CLIPPED_TRIANGLES = 250_000
MAX_COVERAGE_SAMPLES = 1_000_000
DISTANCE_CHUNK = 512
MAX_DISTANCE_CANDIDATES = 1_000_000
COVERAGE_QUERY_CHUNK = 16_384


def _bounds(region: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    bounds = region["bounds_mm"]
    low = np.asarray(bounds["min"], dtype=float)
    high = np.asarray(bounds["max"], dtype=float)
    if (
        low.shape != (3,)
        or high.shape != (3,)
        or not np.isfinite(low).all()
        or not np.isfinite(high).all()
        or not (low < high).all()
    ):
        raise ValueError(
            "surface bounds require finite, increasing min and max vectors in mm"
        )
    return low, high


def _positive_distance(region: dict[str, Any], key: str) -> float:
    value = region[key]
    if type(value) not in (float, int) or not np.isfinite(value) or value <= 0:
        raise ValueError(f"{key} must be a finite positive distance in mm")
    return float(value)


def _clip_plane(
    polygon: np.ndarray, axis: int, boundary: float, keep_greater: bool
) -> np.ndarray:
    """Clip a convex polygon against one axis-aligned half space."""
    if len(polygon) == 0:
        return polygon
    delta = polygon[:, axis] - boundary
    if not keep_greater:
        delta = -delta
    inside = delta >= 0
    if inside.all():
        return polygon
    if not inside.any():
        return polygon[:0]
    output = []
    for index, vertex in enumerate(polygon):
        previous = index - 1
        if (
            inside[previous] != inside[index]
            and delta[previous] != 0
            and delta[index] != 0
        ):
            start = polygon[previous]
            cut = start + (vertex - start) * (
                delta[previous] / (delta[previous] - delta[index])
            )
            cut[axis] = boundary
            output.append(cut)
        if inside[index]:
            output.append(vertex)
    return np.asarray(output)


def _triangle_areas(triangles: np.ndarray) -> np.ndarray:
    cross = np.cross(
        triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
    )
    return 0.5 * np.linalg.norm(cross, axis=1)


def _clip_triangles(
    triangles: np.ndarray, low: np.ndarray, high: np.ndarray
) -> tuple[np.ndarray, np.ndarray, int]:
    triangle_min = triangles.min(axis=1)
    triangle_max = triangles.max(axis=1)
    intersects = np.all(triangle_max >= low, axis=1) & np.all(
        triangle_min <= high, axis=1
    )
    contained = np.all(triangle_min >= low, axis=1) & np.all(
        triangle_max <= high, axis=1
    )
    input_count = int(np.count_nonzero(intersects))
    if input_count > MAX_CLIPPED_TRIANGLES:
        raise ValueError(
            f"surface window intersects {input_count} nominal triangles, "
            f"above the {MAX_CLIPPED_TRIANGLES} inspection limit"
        )
    rows = [triangles[contained]]
    clipped_count = len(rows[0])
    for triangle in triangles[intersects & ~contained]:
        polygon = triangle
        for axis, (lower, upper) in enumerate(zip(low, high, strict=True)):
            polygon = _clip_plane(polygon, axis, lower, keep_greater=True)
            polygon = _clip_plane(polygon, axis, upper, keep_greater=False)
            if len(polygon) < 3:
                break
        if len(polygon) < 3:
            continue
        clipped_count += len(polygon) - 2
        if clipped_count > MAX_CLIPPED_TRIANGLES:
            raise ValueError(
                f"surface window produced {clipped_count} clipped triangles, "
                f"above the {MAX_CLIPPED_TRIANGLES} inspection limit"
            )
        rows.append(
            np.stack(
                [
                    np.broadcast_to(polygon[0], polygon[1:-1].shape),
                    polygon[1:-1],
                    polygon[2:],
                ],
                axis=1,
            )
        )
    clipped = np.concatenate(rows)
    areas = _triangle_areas(clipped)
    if not np.isfinite(areas).all() or not np.isfinite(areas.sum()):
        raise ValueError("unable to compute a finite nominal surface area")
    nondegenerate = areas > 0
    return clipped[nondegenerate], areas[nondegenerate], input_count


def _point_to_surface(triangles: np.ndarray, points: np.ndarray) -> np.ndarray:
    regional_mesh = trimesh.Trimesh(
        vertices=triangles.reshape(-1, 3),
        faces=np.arange(triangles.size // 3).reshape(-1, 3),
        process=False,
    )
    distances = np.empty(len(points))
    # The spatial index usually leaves only a few candidate faces per point.
    # Dense overlapping geometry can return every face, so bound that case too.
    chunk = min(DISTANCE_CHUNK, max(1, MAX_DISTANCE_CANDIDATES // len(triangles)))
    for start in range(0, len(points), chunk):
        end = min(start + chunk, len(points))
        _, batch, _ = trimesh.proximity.closest_point(regional_mesh, points[start:end])
        if (
            batch.shape != (end - start,)
            or not np.isfinite(batch).all()
            or np.any(batch < 0)
        ):
            raise ValueError(
                "point-to-triangle distance evaluation produced invalid samples"
            )
        distances[start:end] = batch
    return distances


def _sample_cells(triangles: np.ndarray, spacing: float):
    """Yield area weights and centroids for cells with edges no longer than spacing."""
    active = triangles
    emitted = 0
    while len(active):
        if emitted + len(active) > MAX_COVERAGE_SAMPLES:
            raise ValueError(
                f"surface coverage needs at least {emitted + len(active)} samples, "
                f"above the {MAX_COVERAGE_SAMPLES} sampling limit"
            )
        edges = np.roll(active, -1, axis=1) - active
        lengths = np.linalg.norm(edges, axis=2)
        longest = np.argmax(lengths, axis=1)
        complete = lengths[np.arange(len(active)), longest] <= spacing
        cells = active[complete]
        emitted += len(cells)
        if len(cells):
            yield cells.mean(axis=1), _triangle_areas(cells)
        active = active[~complete]
        if len(active) == 0:
            break
        if emitted + 2 * len(active) > MAX_COVERAGE_SAMPLES:
            raise ValueError(
                f"surface coverage needs at least {emitted + 2 * len(active)} samples, "
                f"above the {MAX_COVERAGE_SAMPLES} sampling limit"
            )
        axis = longest[~complete]
        indices = np.arange(len(active))
        start = active[indices, axis]
        end = active[indices, (axis + 1) % 3]
        other = active[indices, (axis + 2) % 3]
        middle = start + (end - start) * 0.5
        if np.any(np.all(middle == start, axis=1) | np.all(middle == end, axis=1)):
            raise ValueError(
                "sample_spacing_mm is below the numeric resolution of the surface"
            )
        active = np.concatenate(
            (
                np.stack((start, middle, other), axis=1),
                np.stack((middle, end, other), axis=1),
            )
        )


def _reverse_coverage(
    triangles: np.ndarray, points: np.ndarray, spacing: float, radius: float
) -> tuple[int, float]:
    index = cKDTree(points)
    sampled = 0
    covered_area = 0.0
    for centroids, area in _sample_cells(triangles, spacing):
        sampled += len(centroids)
        for start in range(0, len(centroids), COVERAGE_QUERY_CHUNK):
            end = min(start + COVERAGE_QUERY_CHUNK, len(centroids))
            distances, _ = index.query(centroids[start:end], k=1)
            if not np.isfinite(distances).all():
                raise ValueError("surface coverage evaluation produced invalid samples")
            covered_area += float(area[start:end][distances <= radius].sum())
    return sampled, covered_area


def analyze_surface(
    mesh: trimesh.Trimesh, cloud_mm: np.ndarray, region: dict[str, Any]
) -> dict[str, int | float | None]:
    """Measure cloud-to-triangle distances and CAD-to-cloud coverage for one region.

    Distance statistics describe all distinct observed coordinates in the window.
    They are unsigned and point-weighted. Coverage estimates the fraction of
    clipped CAD area whose sample centroid is within Euclidean radius of an
    eligible observed point. It is a sampling result, not proof of observability
    or visibility. Verification and acceptance gates belong to the caller.
    """
    if region.get("feature_kind") != "surface":
        raise ValueError("surface analysis requires feature_kind 'surface'")
    if not isinstance(mesh, trimesh.Trimesh):
        raise ValueError("surface analysis requires a triangular mesh")
    low, high = _bounds(region)
    spacing = _positive_distance(region, "sample_spacing_mm")
    radius = _positive_distance(region, "coverage_radius_mm")
    points = np.asarray(cloud_mm, dtype=float)
    if points.ndim != 2 or points.shape[1] != 3:
        raise ValueError("observed cloud must have shape (n, 3)")
    if len(points) > MAX_CLOUD_POINTS or len(mesh.faces) > MAX_MESH_FACES:
        raise ValueError(
            f"read {len(points)} cloud points and {len(mesh.faces)} mesh faces, "
            f"limits are {MAX_CLOUD_POINTS} points and {MAX_MESH_FACES} faces"
        )
    if not np.isfinite(points).all() or not np.isfinite(mesh.vertices).all():
        raise ValueError(
            "observed cloud and nominal mesh must contain only finite coordinates"
        )
    if mesh.faces.size and (
        (mesh.faces < 0).any() or (mesh.faces >= len(mesh.vertices)).any()
    ):
        raise ValueError("nominal mesh has a face with an out-of-range vertex index")
    observed = np.unique(
        points[((points >= low) & (points <= high)).all(axis=1)], axis=0
    )
    triangles, areas, intersections = _clip_triangles(mesh.triangles, low, high)
    nominal_area = float(areas.sum())
    result = {
        "p95_mm": None,
        "p99_mm": None,
        "max_mm": None,
        "coverage": None if nominal_area == 0 else 0.0,
        "observed_points": len(observed),
        "cloud_points_read": len(points),
        "nominal_faces_read": len(mesh.faces),
        "nominal_faces_intersecting_bounds": intersections,
        "nominal_triangles_in_region": len(triangles),
        "nominal_area_mm2": nominal_area,
        "covered_area_mm2": None if nominal_area == 0 else 0.0,
        "sample_count": 0,
    }
    if nominal_area == 0 or not len(observed):
        return result
    distances = _point_to_surface(triangles, observed)
    p95, p99 = np.percentile(distances, [95, 99], method="linear")
    sampled, covered_area = _reverse_coverage(triangles, observed, spacing, radius)
    covered_area = min(covered_area, nominal_area)
    result.update(
        p95_mm=float(p95),
        p99_mm=float(p99),
        max_mm=float(distances.max()),
        coverage=covered_area / nominal_area,
        covered_area_mm2=covered_area,
        sample_count=sampled,
    )
    return result
