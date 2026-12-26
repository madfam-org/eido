"""Fail-closed comparison of repeated metric captures to a pinned CAD tessellation."""

import argparse
import json
import os
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

import numpy as np

from intake import (
    HEX,
    assert_keys,
    digest,
    identifier,
    load_capture,
    load_mesh,
    number,
    point,
    read_json,
    target_map,
)
from surface import analyze_surface

FORMAT = "eido.metric-qa.v1"
EXIT = {"pass": 0, "fail": 1, "blocked": 2, "inconclusive": 3}


def validate_profile(profile):
    assert_keys(
        profile,
        (
            "schema",
            "fixture_id",
            "pose_id",
            "classification",
            "approval_ref",
            "geometry_sha256",
            "cad_tessellation_u_mm",
            "fit_targets_mm",
            "check_targets_mm",
            "scale_checks",
            "max_registration_mm",
            "max_scale_error_pct",
            "required_captures",
            "regions",
        ),
        "profile",
    )
    if profile["schema"] != "eido.metric-qa.profile.v1" or profile[
        "classification"
    ] not in {"physical", "synthetic"}:
        raise ValueError("Profile schema or evidence classification is unknown")
    for key in ("fixture_id", "pose_id", "approval_ref"):
        identifier(profile[key], key)
    if not isinstance(profile["geometry_sha256"], str) or not HEX.fullmatch(
        profile["geometry_sha256"]
    ):
        raise ValueError("Profile needs a pinned CAD SHA-256")
    number(profile["cad_tessellation_u_mm"], "CAD tessellation allowance", 0.000001)
    number(profile["max_registration_mm"], "registration limit", 0.000001)
    number(profile["max_scale_error_pct"], "length check limit", 0.000001, 10)
    required = profile["required_captures"]
    if type(required) is not int or not 2 <= required <= 5:
        raise ValueError("Profile must require 2 to 5 independent captures")
    fit = target_map(profile["fit_targets_mm"], "fit targets")
    check = target_map(profile["check_targets_mm"], "check targets")
    if (
        not 4 <= len(fit) <= 64
        or not 3 <= len(check) <= 64
        or fit.keys() & check.keys()
    ):
        raise ValueError(
            "Profile needs separate sets of 4+ fit and 3+ held-out targets"
        )
    lengths = profile["scale_checks"]
    if not isinstance(lengths, list) or not 2 <= len(lengths) <= 12:
        raise ValueError("Profile needs 2 to 12 independent held-out length checks")
    pairs = set()
    for check_length in lengths:
        assert_keys(
            check_length,
            ("first", "second", "distance_mm", "reference_id"),
            "reference length",
        )
        identifier(check_length["reference_id"], "reference ID")
        pair = frozenset((check_length["first"], check_length["second"]))
        if len(pair) != 2 or not pair <= check.keys() or pair in pairs:
            raise ValueError("Length checks must use distinct held-out target pairs")
        pairs.add(pair)
        number(check_length["distance_mm"], "reference length", 0.000001)
    regions = profile["regions"]
    if not isinstance(regions, list) or not 1 <= len(regions) <= 64:
        raise ValueError("Profile must define 1 to 64 inspection regions")
    seen = set()
    for region in regions:
        _validate_region(region)
        if region["id"] in seen:
            raise ValueError("Inspection region IDs must be unique")
        seen.add(region["id"])


def _validate_region(region):
    shared = ("id", "feature_kind", "tolerance_mm", "max_u_mm", "max_repeatability_mm")
    kind = region.get("feature_kind") if isinstance(region, dict) else None
    if kind == "surface":
        assert_keys(
            region,
            (
                *shared,
                "bounds_mm",
                "sample_spacing_mm",
                "coverage_radius_mm",
                "min_coverage",
                "min_points",
            ),
            "surface region",
        )
        bounds = region["bounds_mm"]
        assert_keys(bounds, ("min", "max"), "region bounds")
        low = point(bounds["min"], "region lower bound")
        high = point(bounds["max"], "region upper bound")
        if any(a >= b for a, b in zip(low, high, strict=True)):
            raise ValueError("Region bounds must describe a positive volume")
        spacing = number(region["sample_spacing_mm"], "nominal sampling spacing", 0.05)
        radius = number(region["coverage_radius_mm"], "coverage radius", 0.05)
        if spacing > radius:
            raise ValueError(
                "Nominal sampling spacing must not exceed the coverage radius"
            )
        number(region["min_coverage"], "minimum observed coverage", 0.5, 1)
        if (
            type(region["min_points"]) is not int
            or not 10 <= region["min_points"] <= 100000
        ):
            raise ValueError("Region needs a minimum of 10 to 100,000 observed points")
    elif kind == "contact":
        assert_keys(region, (*shared, "nominal_mm"), "contact region")
        number(region["nominal_mm"], "contact nominal")
    else:
        raise ValueError("Region feature_kind must be surface or contact")
    identifier(region["id"], "region ID")
    for name in ("tolerance_mm", "max_u_mm", "max_repeatability_mm"):
        number(region[name], name, 0.000001)
    if region["max_u_mm"] >= region["tolerance_mm"]:
        raise ValueError(
            "Maximum allowed uncertainty must be smaller than the tolerance"
        )


def _blank_region(region):
    return {
        "id": region["id"],
        "feature_kind": region["feature_kind"],
        "status": "blocked",
        "minimum_coverage": None,
        "required_coverage": region.get("min_coverage"),
        "p95_mm": None,
        "p99_mm": None,
        "max_mm": None,
        "repeatability_mm": None,
        "expanded_uncertainty_mm": None,
        "tolerance_mm": region["tolerance_mm"],
        "reads": [],
        "findings": [],
    }


def _surface_read(region, capture, mesh, profile):
    metrics = analyze_surface(mesh, capture["points"], region)
    registration = capture["registration"]
    radius = max(
        np.linalg.norm(np.asarray(corner) - registration["nominal_fit_center_mm"])
        for corner in (
            (x, y, z)
            for x in (region["bounds_mm"]["min"][0], region["bounds_mm"]["max"][0])
            for y in (region["bounds_mm"]["min"][1], region["bounds_mm"]["max"][1])
            for z in (region["bounds_mm"]["min"][2], region["bounds_mm"]["max"][2])
        )
    )
    # Conservative addition avoids treating correlated errors as independent.
    uncertainty = (
        capture["sensor_u_mm"]
        + profile["cad_tessellation_u_mm"]
        + max(registration["fit_max_mm"], registration["holdout_max_mm"])
        + registration["scale_max_error_pct"] * radius / 100
    )
    return {**metrics, "expanded_uncertainty_mm": float(uncertainty)}


def _region_result(region, captures, mesh, profile):
    result = _blank_region(region)
    findings = result["findings"]
    reads = result["reads"]
    surface = region["feature_kind"] == "surface"
    receipt_ids = set()
    for capture in captures:
        try:
            if surface:
                read = _surface_read(region, capture, mesh, profile)
            else:
                contact = capture["contact"].get(region["id"])
                if contact is None or contact["receipt_id"] in receipt_ids:
                    raise ValueError(
                        "needs an independent direct measurement for each setup"
                    )
                receipt_ids.add(contact["receipt_id"])
                departure = contact["value_mm"] - region["nominal_mm"]
                read = {
                    "p95_mm": abs(departure),
                    "p99_mm": abs(departure),
                    "max_mm": abs(departure),
                    "signed_departure_mm": departure,
                    "expanded_uncertainty_mm": contact["expanded_uncertainty_mm"],
                    "coverage": None,
                    "contact_receipt_id": contact["receipt_id"],
                }
            reads.append({"capture_id": capture["capture_id"], **read})
        except ValueError as error:
            findings.append(f"{capture['capture_id']}: {error}")
    scores = [read for read in reads if read["p99_mm"] is not None]
    for metric in ("p95_mm", "p99_mm", "max_mm", "expanded_uncertainty_mm"):
        result[metric] = max((read[metric] for read in scores), default=None)
    if surface:
        result["minimum_coverage"] = min(
            (read["coverage"] for read in reads if read["coverage"] is not None),
            default=None,
        )
        for read in reads:
            coverage = read["coverage"]
            if (
                coverage is None
                or coverage < region["min_coverage"]
                or read["observed_points"] < region["min_points"]
            ):
                findings.append(
                    f"{read['capture_id']}: insufficient nominal support or observed coverage"
                )
    if len(scores) != len(captures) or findings:
        if not findings:
            findings.append("A declared region has no supported observations")
        return result
    repeat = [read["p99_mm" if surface else "signed_departure_mm"] for read in scores]
    result["repeatability_mm"] = max(repeat) - min(repeat)
    if result["expanded_uncertainty_mm"] > region["max_u_mm"]:
        findings.append("Expanded uncertainty exceeds the inspection profile limit")
        return result
    if result["repeatability_mm"] > region["max_repeatability_mm"]:
        result["status"] = "inconclusive"
        findings.append("Independent setups disagree beyond the repeatability limit")
        return result
    tolerance = region["tolerance_mm"]
    if all(
        read["p99_mm"] - read["expanded_uncertainty_mm"] > tolerance for read in scores
    ):
        result["status"] = "fail"
        findings.append(
            "Independent reads exceed the tolerance after accounting for uncertainty"
        )
    elif all(
        read["max_mm"] + read["expanded_uncertainty_mm"] <= tolerance for read in scores
    ):
        result["status"] = "pass"
    else:
        result["status"] = "inconclusive"
        findings.append(
            "A measured interval overlaps the tolerance or a local deviation needs inspection"
        )
    return result


def assess(profile_path, mesh_path, capture_paths):
    profile, profile_sha = read_json(Path(profile_path))
    validate_profile(profile)
    report = {
        "schema": FORMAT,
        "fixture_id": profile["fixture_id"],
        "pose_id": profile["pose_id"],
        "approval_ref": profile["approval_ref"],
        "classification": profile["classification"],
        "geometry_sha256": profile["geometry_sha256"],
        "profile_sha256": profile_sha,
        "status": "blocked",
        "confidence": "insufficient",
        "findings": [],
        "captures": [],
        "regions": [_blank_region(region) for region in profile["regions"]],
        "evaluation": {
            "algorithm_sha256": {
                name: digest(Path(__file__).with_name(name).read_bytes())
                for name in ("metric_qa.py", "intake.py", "surface.py")
            },
            "engine_versions": {
                name: version(name) for name in ("numpy", "scipy", "trimesh", "rtree")
            },
        },
    }
    mesh = load_mesh(Path(mesh_path), profile["geometry_sha256"])
    if not profile["required_captures"] <= len(capture_paths) <= 5:
        report["findings"].append(
            f"Need {profile['required_captures']} to 5 independent captures"
        )
        return report
    captures = []
    for index, path in enumerate(capture_paths, start=1):
        try:
            captures.append(load_capture(Path(path), profile))
        except (OSError, TypeError, ValueError, OverflowError) as error:
            report["findings"].append(f"Capture {index}: {error}")
    report["captures"] = [
        {
            key: value
            for key, value in capture.items()
            if key not in {"points", "contact"}
        }
        for capture in captures
    ]
    for key in ("capture_id", "setup_id", "cloud_sha256"):
        if len({case[key] for case in captures}) != len(captures):
            report["findings"].append(
                f"Repeated capture evidence {key}; acquire a fresh setup"
            )
    if report["findings"]:
        return report
    regions = [
        _region_result(region, captures, mesh, profile) for region in profile["regions"]
    ]
    statuses = {region["status"] for region in regions}
    if "fail" in statuses:
        status = "fail"
    elif "blocked" in statuses:
        status = "blocked"
    elif "inconclusive" in statuses:
        status = "inconclusive"
    else:
        status = "pass"
    report["status"] = status
    report["regions"] = regions
    if statuses <= {"fail", "pass"} and profile["classification"] == "physical":
        report["confidence"] = "high"
    report["findings"] = [
        f"{region['id']}: {finding}"
        for region in regions
        for finding in region["findings"]
    ]
    if profile["classification"] == "synthetic":
        report["findings"].append(
            "Synthetic fixture. Use this report to check the workflow."
        )
    return report


def write_report(destination, report):
    path = Path(destination)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(
                (
                    json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
                    + "\n"
                ).encode()
            )
            output.flush()
            os.fsync(output.fileno())
            os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--mesh", required=True)
    parser.add_argument("--capture", action="append", default=[])
    parser.add_argument(
        "--output", required=True, help="New output file in local protected storage"
    )
    args = parser.parse_args()
    try:
        report = assess(args.profile, args.mesh, args.capture)
        write_report(args.output, report)
    except (OSError, TypeError, ValueError, OverflowError) as error:
        print(f"Evidence refused: {error}", file=sys.stderr)
        return 2
    print(
        f"geometry={report['geometry_sha256']} captures={len(report['captures'])} "
        f"regions={len(report['regions'])} status={report['status']} confidence={report['confidence']}"
    )
    return EXIT[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
