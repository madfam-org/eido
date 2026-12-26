export const REPORT_SCHEMA = "eido.metric-qa.v1";
export const REPORT_MAX_BYTES = 2 * 1024 * 1024;

export type ReportStatus = "pass" | "fail" | "inconclusive" | "blocked";
type Confidence = "high" | "insufficient";
type Classification = "synthetic" | "physical";

export type Region = {
  id: string;
  status: ReportStatus;
  minimum_coverage: number | null;
  required_coverage: number | null;
  p95_mm: number | null;
  tolerance_mm: number;
  repeatability_mm: number | null;
  expanded_uncertainty_mm: number | null;
  feature_kind: "surface" | "contact" | null;
};

export type Report = {
  fixture_id: string;
  pose_id: string | null;
  status: ReportStatus;
  classification: Classification;
  confidence: Confidence;
  geometry_sha256: string;
  findings: string[];
  regions: Region[];
};

const statuses = new Set<ReportStatus>(["pass", "fail", "inconclusive", "blocked"]);

function invalid(field: string): never {
  throw new Error(`The report has invalid ${field}. Open a fresh Eido metric QA report.`);
}

function object(value: unknown, field: string): Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : invalid(field);
}

function label(value: unknown, field: string, max: number): string {
  return typeof value === "string" && value.length <= max && value.trim().length > 0
    ? value
    : invalid(field);
}

function status(value: unknown, field: string): ReportStatus {
  return typeof value === "string" && statuses.has(value as ReportStatus)
    ? (value as ReportStatus)
    : invalid(field);
}

function numeric(value: unknown, field: string, upper = Infinity): number | null {
  if (value === null) return null;
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= upper
    ? value
    : invalid(field);
}

export function readMetricQaReport(text: string): Report {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw new Error("This file isn’t valid JSON. Open the JSON exported by Eido metric QA.");
  }
  const report = object(parsed, "report data");
  if (report.schema !== REPORT_SCHEMA) {
    throw new Error("This report format isn’t supported. Export a metric QA v1 report from Eido.");
  }
  const geometry = label(report.geometry_sha256, "geometry digest", 64);
  if (!/^[a-f\d]{64}$/.test(geometry)) invalid("geometry digest");
  const confidence = report.confidence;
  if (confidence !== "high" && confidence !== "insufficient") invalid("confidence");
  const classification = report.classification;
  if (classification !== "synthetic" && classification !== "physical") invalid("evidence classification");
  const overall = status(report.status, "overall status");
  if (confidence === "high" && classification !== "physical") invalid("reported confidence");
  // Early intake failures intentionally include incomplete or duplicate captures.
  // Only a blocked result can be emitted before the independence checks run.
  if (overall !== "blocked") {
    if (!Array.isArray(report.captures) || report.captures.length < 2 || report.captures.length > 5) {
      invalid("independent captures");
    }
    const setups = new Set<string>();
    const clouds = new Set<string>();
    const captures = new Set<string>();
    for (const raw of report.captures) {
      const capture = object(raw, "capture evidence");
      const id = label(capture.capture_id, "capture ID", 64);
      const setup = label(capture.setup_id, "setup ID", 64);
      const cloud = label(capture.cloud_sha256, "cloud digest", 64);
      if (!/^[a-f\d]{64}$/.test(cloud) || setups.has(setup) || clouds.has(cloud) || captures.has(id)) {
        invalid("independent capture evidence");
      }
      captures.add(id);
      setups.add(setup);
      clouds.add(cloud);
    }
  }
  if (!Array.isArray(report.findings) || report.findings.length > 500) invalid("findings");
  if (!Array.isArray(report.regions) || report.regions.length > 500) invalid("regions");

  const ids = new Set<string>();
  const regions = report.regions.map((raw: unknown): Region => {
    const region = object(raw, "region data");
    const id = label(region.id, "region ID", 120);
    if (ids.has(id)) invalid("duplicate region IDs");
    ids.add(id);
    const tolerance = numeric(region.tolerance_mm, "region tolerance");
    if (tolerance === null || tolerance <= 0) invalid("region tolerance");
    const feature_kind = region.feature_kind ?? null;
    if (feature_kind !== "surface" && feature_kind !== "contact" && feature_kind !== null) {
      invalid("feature kind");
    }
    return {
      id,
      status: status(region.status, "region status"),
      minimum_coverage: numeric(region.minimum_coverage, "region coverage", 1),
      required_coverage: numeric(region.required_coverage ?? null, "required region coverage", 1),
      p95_mm: numeric(region.p95_mm, "region p95 deviation"),
      tolerance_mm: tolerance,
      repeatability_mm: numeric(region.repeatability_mm, "region repeatability"),
      expanded_uncertainty_mm: numeric(region.expanded_uncertainty_mm ?? null, "region uncertainty"),
      feature_kind: feature_kind === "surface" || feature_kind === "contact" ? feature_kind : null,
    };
  });
  // Match the producer's aggregate precedence, including a failed measurement
  // alongside a blocked region. This validates the report, not the specimen.
  const outcomes = new Set(regions.map((region) => region.status));
  const expected = (["fail", "blocked", "inconclusive", "pass"] as const).find((s) => outcomes.has(s));
  if (overall !== expected) invalid("overall status");
  if (confidence === "high" && (outcomes.has("blocked") || outcomes.has("inconclusive"))) {
    invalid("reported confidence");
  }
  for (const region of regions) {
    if (region.status !== "pass") continue;
    if (!region.feature_kind || region.p95_mm === null || region.p95_mm > region.tolerance_mm ||
        region.repeatability_mm === null || region.expanded_uncertainty_mm === null ||
        region.expanded_uncertainty_mm > region.tolerance_mm) invalid("pass evidence");
    if (region.feature_kind === "surface" && (region.minimum_coverage === null ||
        region.required_coverage === null || region.minimum_coverage < region.required_coverage)) {
      invalid("surface coverage");
    }
  }

  return {
    fixture_id: label(report.fixture_id, "fixture ID", 160),
    pose_id: report.pose_id === undefined ? null : label(report.pose_id, "pose ID", 160),
    status: overall,
    classification,
    confidence,
    geometry_sha256: geometry,
    findings: report.findings.map((finding: unknown) => label(finding, "finding text", 2000)),
    regions,
  };
}
