import type { Metadata } from "next";
import Link from "next/link";
import MetricQaReview from "./review";

export const metadata: Metadata = {
  title: "Metric QA · Eido",
  description: "Review a local capture-to-CAD QA report.",
  robots: { index: false, follow: false },
};

export default function QaPage() {
  return (
    <main className="min-h-screen selection:bg-sky-500/30">
      <header className="border-b border-white/10">
        <nav aria-label="Eido" className="mx-auto flex max-w-6xl items-center gap-4 px-5 sm:px-8">
          <Link href="/" prefetch={false} className="inline-flex min-h-14 items-center text-lg font-semibold text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-sky-400">
            Eido
          </Link>
          <span aria-hidden="true" className="h-5 w-px bg-white/15" />
          <Link href="/" prefetch={false} className="inline-flex min-h-14 items-center text-sm text-slate-300 hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-sky-400">
            Capture gallery
          </Link>
        </nav>
      </header>
      <div className="mx-auto max-w-6xl px-5 py-10 sm:px-8 sm:py-14">
        <h1 className="text-3xl font-semibold tracking-tight text-white sm:text-4xl">Metric QA</h1>
        <p className="mt-3 max-w-2xl text-slate-300">
          Review capture-to-CAD deviations, coverage and repeatability against a pinned geometry revision.
        </p>
        <MetricQaReview />
      </div>
    </main>
  );
}
