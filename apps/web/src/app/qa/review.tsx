"use client";

import { type ChangeEvent, useRef, useState } from "react";
import {
  readMetricQaReport,
  REPORT_MAX_BYTES,
  type Region,
  type Report,
  type ReportStatus,
} from "@/lib/metricQaReport";

const STATUS_TEXT: Record<ReportStatus, string> = {
  pass: "Pass",
  fail: "Fail",
  inconclusive: "Inconclusive",
  blocked: "Blocked",
};

const STATUS_STYLE: Record<ReportStatus, string> = {
  pass: "bg-emerald-950 text-emerald-300",
  fail: "bg-rose-950 text-rose-300",
  inconclusive: "bg-amber-950 text-amber-300",
  blocked: "bg-slate-800 text-slate-200",
};

const DETAILS = [
  { key: "minimum_coverage", label: "Coverage", percent: true },
  { key: "p95_mm", label: "P95 deviation", percent: false },
  { key: "tolerance_mm", label: "Tolerance", percent: false },
  { key: "repeatability_mm", label: "Repeatability", percent: false },
] as const;

const number = new Intl.NumberFormat("en", { maximumFractionDigits: 3 });
const percent = new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 1 });
const focus = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-400";

function RegionStatus({ status }: { status: ReportStatus }) {
  return (
    <span className={`inline-flex w-fit rounded-full px-2.5 py-1 text-sm font-medium ${STATUS_STYLE[status]}`}>
      {STATUS_TEXT[status]}
    </span>
  );
}

function display(value: number | null, asPercent: boolean): string {
  if (value === null) return "Unavailable";
  return asPercent ? percent.format(value) : `${number.format(value)} mm`;
}

function RegionRow({ region }: { region: Region }) {
  return (
    <li className="grid gap-3 border-t border-white/10 px-4 py-4 sm:px-5 lg:grid-cols-[minmax(9rem,1.4fr)_minmax(7rem,1fr)_repeat(4,minmax(0,1fr))] lg:items-center lg:gap-4">
      <div className="flex min-w-0 items-start justify-between gap-3 lg:contents">
        <h3 className="min-w-0 break-words font-medium text-white">{region.id}</h3>
        <RegionStatus status={region.status} />
      </div>
      <dl className="grid grid-cols-2 gap-x-3 gap-y-3 tabular-nums lg:contents [&>div]:min-w-0">
        {DETAILS.map(({ key, label, percent }) => (
          <div key={key}>
            <dt className="text-sm text-slate-400 lg:sr-only">
              {key === "p95_mm" && region.feature_kind === "contact" ? "Worst deviation" : label}
            </dt>
            <dd className="break-words text-slate-200">{display(region[key], percent)}</dd>
            {key === "minimum_coverage" && region.required_coverage !== null && (
              <dd className="text-xs leading-relaxed text-slate-400">{display(region.required_coverage, true)} required</dd>
            )}
            {key === "p95_mm" && region.feature_kind === "contact" && (
              <dd className="hidden text-xs leading-relaxed text-slate-400 lg:block">Worst departure</dd>
            )}
            {key === "tolerance_mm" && region.expanded_uncertainty_mm !== null && (
              <dd className="text-xs leading-relaxed text-slate-400">Uncertainty {display(region.expanded_uncertainty_mm, false)}</dd>
            )}
          </div>
        ))}
      </dl>
    </li>
  );
}

function Findings({ findings }: { findings: string[] }) {
  return (
    <section aria-labelledby="qa-findings" className="border-b border-white/10 pb-6">
      <h2 id="qa-findings" className="text-lg font-semibold text-white">Findings</h2>
      {findings.length ? (
        <ul className="mt-3 max-w-3xl list-disc space-y-2 pl-5 text-sm leading-relaxed text-slate-200">
          {findings.map((finding, index) => <li className="break-words" key={index}>{finding}</li>)}
        </ul>
      ) : (
        <p className="mt-2 text-sm text-slate-400">The report records no findings.</p>
      )}
    </section>
  );
}

function Review({ report }: { report: Report }) {
  return (
    <article aria-labelledby="qa-result">
      <header className="border-b border-white/10 pb-6">
        <div className="flex flex-wrap items-baseline gap-3">
          <h2 id="qa-result" className="text-2xl font-semibold text-white">Report result</h2>
          <RegionStatus status={report.status} />
        </div>
        <dl className="mt-4 grid grid-cols-2 gap-x-4 gap-y-4 text-sm lg:grid-cols-[minmax(8rem,1fr)_minmax(7rem,1fr)_minmax(7rem,1fr)_minmax(0,2fr)]">
          <div>
            <dt className="text-slate-400">Evidence</dt>
            <dd className="mt-1 text-slate-100">{report.classification === "physical" ? "Physical" : "Synthetic"}</dd>
          </div>
          <div>
            <dt className="text-slate-400">Fixture</dt>
            <dd className="mt-1 break-words text-slate-100">{report.fixture_id}</dd>
            {report.pose_id && <dd className="mt-1 break-words text-xs text-slate-400">Pose {report.pose_id}</dd>}
          </div>
          <div>
            <dt className="text-slate-400">Confidence</dt>
            <dd className="mt-1 text-slate-100">{report.confidence === "high" ? "High" : "Insufficient"}</dd>
          </div>
          <div className="col-span-2 min-w-0 lg:col-span-1">
            <dt className="text-slate-400">Geometry SHA-256</dt>
            <dd className="mt-1 break-all font-mono text-xs leading-relaxed text-slate-200">{report.geometry_sha256}</dd>
          </div>
        </dl>
      </header>

      <div className="mt-6 space-y-6">
        <Findings findings={report.findings} />
        <section aria-labelledby="qa-regions">
          <h2 id="qa-regions" className="text-lg font-semibold text-white">Regions</h2>
          <p className="mt-1 max-w-2xl text-sm leading-relaxed text-slate-400">Coverage shows the lowest value across repeats. Deviations use the 95th percentile for surfaces and the worst departure for contact measurements.</p>
          {report.regions.length ? (
            <div className="mt-4 overflow-hidden rounded-lg border border-white/10 bg-white/[0.025]">
              <div aria-hidden="true" className="hidden grid-cols-[minmax(9rem,1.4fr)_minmax(7rem,1fr)_repeat(4,minmax(0,1fr))] gap-4 px-5 py-3 text-sm text-slate-400 lg:grid">
                <span>Region</span>
                <span>Status</span>
                {DETAILS.map(({ key, label }) => <span key={key}>{key === "p95_mm" ? "Deviation" : label}</span>)}
              </div>
              <ul aria-label="Region results">
                {report.regions.map((region) => <RegionRow key={region.id} region={region} />)}
              </ul>
            </div>
          ) : (
            <p className="mt-3 text-sm text-slate-300">There are no regional measurements in this report.</p>
          )}
        </section>
      </div>
    </article>
  );
}

type ReviewState =
  | { phase: "empty" | "reading" }
  | { phase: "error"; message: string }
  | { phase: "loaded"; report: Report };

export default function MetricQaReview() {
  const [state, setState] = useState<ReviewState>({ phase: "empty" });
  const fileInput = useRef<HTMLInputElement>(null);
  const openButton = useRef<HTMLButtonElement>(null);

  async function openReport(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = "";
    if (!file) return;
    if (file.size > REPORT_MAX_BYTES) {
      setState({ phase: "error", message: "This file exceeds 2 MB. Open the compact JSON report from Eido metric QA." });
      return;
    }
    setState({ phase: "reading" });
    try {
      const text = await file.text();
      try {
        setState({ phase: "loaded", report: readMetricQaReport(text) });
      } catch (error) {
        setState({ phase: "error", message: (error as Error).message });
      }
    } catch {
      setState({ phase: "error", message: "This file couldn’t be read. Save a local copy and open it again." });
    }
  }

  function clearReport() {
    setState({ phase: "empty" });
    openButton.current?.focus();
  }

  const reading = state.phase === "reading";

  return (
    <>
      <div className="mb-9 mt-6 flex flex-wrap items-center gap-x-2 gap-y-3 sm:gap-x-4">
        <input
          ref={fileInput}
          type="file"
          aria-label="Metric QA report file"
          accept="application/json,.json"
          onChange={openReport}
          hidden
          disabled={reading}
        />
        <button
          ref={openButton}
          type="button"
          className={`min-h-11 rounded-lg bg-sky-400 px-4 text-sm font-semibold text-slate-950 hover:bg-sky-300 disabled:cursor-wait disabled:opacity-60 ${focus}`}
          onClick={() => fileInput.current?.click()}
          disabled={reading}
        >
          {state.phase === "loaded" ? "Open another report" : "Open QA report"}
        </button>
        {state.phase === "loaded" && (
          <button type="button" className={`min-h-11 rounded-lg px-2 text-sm font-medium text-slate-200 hover:text-white ${focus}`} onClick={clearReport}>
            Clear report
          </button>
        )}
        <p className="basis-full text-sm text-slate-400 sm:basis-auto">The report stays in this browser tab.</p>
      </div>

      <div role="status" aria-live="polite" className={reading ? "mb-5 text-sm text-slate-300" : "sr-only"}>
        {reading ? "Reading report…" : state.phase === "loaded" ? `Report loaded. ${STATUS_TEXT[state.report.status]}.` : ""}
      </div>

      {state.phase === "empty" && (
        <section className="border-t border-white/10 pt-6">
          <h2 className="text-lg font-semibold text-white">No report open</h2>
          <p className="mt-2 max-w-xl text-sm leading-relaxed text-slate-400">
            Open a JSON report exported by the Eido metric QA tool to inspect its measurement evidence.
          </p>
        </section>
      )}

      {state.phase === "error" && (
        <p role="alert" className="max-w-2xl rounded-lg border border-rose-900 bg-rose-950/50 px-4 py-3 text-sm leading-relaxed text-rose-200">
          {state.message}
        </p>
      )}

      {state.phase === "loaded" && <Review report={state.report} />}
    </>
  );
}
