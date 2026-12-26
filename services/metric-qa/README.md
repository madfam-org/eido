# Eido local metric QA

The local QA stage turns rectified calibrated depth frames into a traceable point cloud, then compares two or more independent captures of the same pose with the evaluated CAD surface. Keep the files under approved access-controlled storage. The evidence review at `/qa` opens the resulting JSON from the local device. [Capture and inspection workflow](../../docs/metric-qa.md)

```sh
python -m pip install -r services/metric-qa/requirements.txt
python services/metric-qa/depth_fusion.py frames-a.json scan-a.npy
python services/metric-qa/metric_qa.py \
  --profile profile.json --mesh nominal-mm.stl \
  --capture capture-a.json --capture capture-b.json --output fit-report.json
```

Repeat the depth fusion with an independently acquired second setup. Use the output cloud SHA-256 in the capture manifest. Depth fusion accepts calibrated optical-axis depths, intrinsics, a camera-to-capture pose and an optional foreground mask. See the [depth manifest fields](depth_fusion.py). A dense, calibrated point-only PLY or a CSV with an explicit unit header can also supply observations. A splat may accompany the evidence through its digest and a separate visual review.

## Inspection inputs

- A `eido.metric-qa.profile.v1` profile pins the CAD STL hash, an inspection approval reference, fixture and pose, tessellation allowance, metric registration and scale limits, and inspection regions. Use four or more non-coplanar fit targets and three or more distinct held-out targets. Take at least two reference lengths among the holdouts. The fixed registration uses rotation and translation. It preserves the physical scale supplied by the capture.
- An `eido.metric-qa.capture.v1` manifest records the independent setup and capture IDs, capture date, fixture and pose IDs, point cloud path and hash, source method, units, calibration receipt and validity date, observed fixture targets, and any independently gauged features. The checker requires two to five independent capture manifests and distinct setup, capture and cloud identities.
- Surface regions specify an inspection AABB, sample spacing, reverse-coverage radius and minimum coverage. Choose bounds wide enough to retain plausible departures and narrow enough to exclude adjacent unrelated surfaces. Contact regions specify the nominal physical dimension and require a distinct measurement receipt per setup. Each region has a tolerance, maximum uncertainty and maximum repeatability difference.
- `classification` is `synthetic` for fixtures or `physical` for supplied calibrated evidence. Physical status is conditional on the recorded approval, calibration and independence being true. Maintain the original receipts and review them before accepting production.

## Decision rule

Distance statistics use unsigned cloud-to-CAD distances within each declared region. Coverage estimates the area represented by the measured cloud using deterministic CAD sampling. The comparison uses the worst reported uncertainty and repeats. A pass requires the maximum measured departure plus its uncertainty to fit within tolerance in all repeats. Repeated p99 departures beyond tolerance after uncertainty support failure. Borderline values or inconsistent repeats are inconclusive. Missing coverage, rejected registration, unmeasured contact features or excessive uncertainty block a pass. Repeatability here compares the reported per-region p99 values or paired contact dimensions.

A report is immutable by default. The CLI writes a new report atomically and returns `0` for pass, `1` for fail, `2` for blocked or refused evidence, and `3` for inconclusive. CI exercises each outcome with synthetic data. Only sufficient physical evidence can yield high confidence. Reports cover declared dimensional features at the captured pose. Use separate evidence for structural loading, bonding, glass safety, sealing, or thermal performance.
