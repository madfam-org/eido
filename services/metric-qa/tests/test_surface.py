"""Analytic geometry checks for distances, sampled area and missing evidence."""

import json
import sys
from pathlib import Path

import numpy as np
import pytest
import trimesh

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import surface  # noqa: E402
from surface import analyze_surface  # noqa: E402


def mesh(vertices, faces):
    return trimesh.Trimesh(vertices=vertices, faces=faces, process=False)


def panel():
    return mesh(
        [[0, 0, 0], [10, 0, 0], [10, 10, 0], [0, 10, 0]], [[0, 1, 2], [0, 2, 3]]
    )


def region(low=(-1, -1, -5), high=(11, 11, 5), spacing=0.5, radius=0.8):
    return {
        "id": "face",
        "feature_kind": "surface",
        "bounds_mm": {"min": low, "max": high},
        "tolerance_mm": 0.6,
        "min_coverage": 0.9,
        "sample_spacing_mm": spacing,
        "coverage_radius_mm": radius,
        "min_points": 1,
    }


def test_distances_are_to_triangle_interiors_and_count_distinct_observations():
    coordinates = np.array([[5, 5, 1], [5, 5, -1], [5, 5, -1], [15, 5, 1]])
    stats = analyze_surface(panel(), coordinates, region())
    assert stats["observed_points"] == 2
    assert stats["cloud_points_read"] == 4
    assert stats["p95_mm"] == pytest.approx(1)
    assert stats["p99_mm"] == pytest.approx(1)
    assert stats["max_mm"] == pytest.approx(1)
    assert stats["coverage"] == 0
    assert stats["nominal_area_mm2"] == pytest.approx(100)


def test_region_clips_triangles_crossing_bounds_without_an_inside_vertex():
    sheet = mesh([[0, 0, 0], [10, 0, 0], [0, 10, 0]], [[0, 1, 2]])
    stats = analyze_surface(
        sheet, np.array([[3.5, 3.5, 0.25]]), region((3, 3, -1), (4, 4, 1), radius=2)
    )
    assert stats["nominal_faces_intersecting_bounds"] == 1
    assert stats["nominal_area_mm2"] == pytest.approx(1)
    assert stats["p95_mm"] == pytest.approx(0.25)
    assert stats["coverage"] == pytest.approx(1)


def test_nearest_distance_uses_clipped_border_instead_of_outside_face():
    sheet = mesh([[0, 0, 0], [2, 4, 0], [0, 0, 2]], [[0, 1, 2]])
    stats = analyze_surface(
        sheet, np.array([[1.5, 0.8, 0.25]]), region((0, 0, 0), (2, 1, 2))
    )
    assert stats["max_mm"] == pytest.approx(np.sqrt(1.04))


def test_reverse_coverage_is_area_weighted_and_repeatable():
    # The observed small square is split into four triangles, while the larger
    # one uses only two. Coverage weights their areas and not these face counts.
    sheet = mesh(
        [
            [0, 0, 0],
            [3, 0, 0],
            [3, 3, 0],
            [0, 3, 0],
            [7, 0, 0],
            [8, 0, 0],
            [8, 1, 0],
            [7, 1, 0],
            [7.5, 0.5, 0],
        ],
        [[0, 1, 2], [0, 2, 3], [4, 5, 8], [5, 6, 8], [6, 7, 8], [7, 4, 8]],
    )
    coordinates = np.array([[7.5, 0.5, 0]])
    stats = analyze_surface(sheet, coordinates, region())
    assert stats == analyze_surface(sheet, coordinates, region())
    assert stats["nominal_area_mm2"] == pytest.approx(10)
    assert stats["covered_area_mm2"] == pytest.approx(1)
    assert stats["coverage"] == pytest.approx(0.1)
    assert stats["sample_count"] > 6


def test_unobserved_and_no_nominal_support_remain_distinct_and_json_safe():
    no_capture = analyze_surface(panel(), np.zeros((0, 3)), region())
    assert no_capture["observed_points"] == no_capture["sample_count"] == 0
    assert no_capture["coverage"] == 0
    assert no_capture["p95_mm"] is None
    assert no_capture["nominal_area_mm2"] == pytest.approx(100)
    no_nominal = analyze_surface(
        panel(), np.array([[5, 5, 2]]), region((0, 0, 1), (10, 10, 3))
    )
    assert no_nominal["observed_points"] == 1
    assert no_nominal["nominal_triangles_in_region"] == 0
    assert no_nominal["coverage"] is None
    assert no_nominal["max_mm"] is None
    json.dumps([no_capture, no_nominal], allow_nan=False)


def test_invalid_samples_and_resource_limits_do_not_emit_a_result(monkeypatch):
    with pytest.raises(ValueError, match="finite coordinates"):
        analyze_surface(panel(), np.array([[5, 5, float("nan")]]), region())
    monkeypatch.setattr(surface, "MAX_COVERAGE_SAMPLES", 4)
    with pytest.raises(ValueError, match="above the 4 sampling limit"):
        analyze_surface(panel(), np.array([[5, 5, 0]]), region(spacing=0.05))
    monkeypatch.setattr(surface, "MAX_CLOUD_POINTS", 0)
    with pytest.raises(ValueError, match="read 1 cloud points and 2 mesh faces"):
        analyze_surface(panel(), np.array([[5, 5, 0]]), region())
