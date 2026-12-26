// Run the same TypeScript parser used by the file picker without starting Next.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import ts from "typescript";

const source = readFileSync(new URL("../src/lib/metricQaReport.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { readMetricQaReport } = await import("data:text/javascript;base64," + Buffer.from(outputText).toString("base64"));

function fixture() {
  return {
    schema: "eido.metric-qa.v1", classification: "physical", confidence: "high",
    fixture_id: "box", pose_id: "closed", geometry_sha256: "c".repeat(64),
    status: "pass", findings: [],
    captures: ["a", "b"].map((key) => ({
      capture_id: "scan-" + key, setup_id: "setup-" + key, cloud_sha256: key.repeat(64),
    })),
    regions: [{
      id: "face", feature_kind: "surface", status: "pass",
      minimum_coverage: 0.99, required_coverage: 0.98, tolerance_mm: 1,
      p95_mm: 0.4, repeatability_mm: 0.01, expanded_uncertainty_mm: 0.1,
    }],
  };
}

const read = (report) => readMetricQaReport(JSON.stringify(report));

test("displays physical and synthetic outcomes without upgrading confidence", () => {
  const report = fixture();
  assert.equal(read(report).confidence, "high");
  report.classification = "synthetic";
  assert.throws(() => read(report));
  report.confidence = "insufficient";
  assert.equal(read(report).confidence, "insufficient");
});

test("an early blocked report can lack measurements and captures", () => {
  const report = fixture();
  report.status = report.regions[0].status = "blocked";
  report.captures = [];
  report.confidence = "insufficient";
  Object.assign(report.regions[0], {
    p95_mm: null, repeatability_mm: null, minimum_coverage: null, expanded_uncertainty_mm: null,
  });
  assert.equal(read(report).regions[0].p95_mm, null);
});

test("contact measurements need no surface coverage", () => {
  const report = fixture();
  Object.assign(report.regions[0], { feature_kind: "contact", minimum_coverage: null, required_coverage: null });
  assert.equal(read(report).regions[0].feature_kind, "contact");
});

for (const field of ["capture_id", "cloud_sha256", "setup_id"]) {
  test("rejects repeated " + field + " in independent evidence", () => {
    const report = fixture();
    report.captures[1][field] = report.captures[0][field];
    assert.throws(() => read(report));
  });
}

test("does not report a pass on missing or contradictory evidence", () => {
  for (const edit of [
    { p95_mm: null }, { p95_mm: 1.3 }, { minimum_coverage: 0.5 },
    { required_coverage: null }, { repeatability_mm: null }, { expanded_uncertainty_mm: null },
    { feature_kind: null }, { status: "blocked" }, { status: "fail" },
  ]) {
    const report = fixture();
    Object.assign(report.regions[0], edit);
    assert.throws(() => read(report), JSON.stringify(edit));
  }
});

test("checks the producer's outcome precedence across mixed regions", () => {
  const report = fixture();
  report.status = "fail";
  assert.throws(() => read(report));
  report.regions.push({ ...report.regions[0], id: "second", status: "fail", p95_mm: 2 });
  assert.equal(read(report).status, "fail");
  report.regions[0].status = "blocked";
  assert.throws(() => read(report));
  report.confidence = "insufficient";
  assert.equal(read(report).status, "fail");
});
