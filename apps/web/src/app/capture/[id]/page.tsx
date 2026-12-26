"use client";

import { Component, type ReactNode, Suspense, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { Canvas } from "@react-three/fiber";
import { OrbitControls, Html, useProgress, useGLTF, Center } from "@react-three/drei";
import { motion } from "framer-motion";
import useSWR from "swr";

import SpzPoints, { useSpz } from "@/components/SpzPoints";
import { authHeaders, getStoredToken } from "@/lib/januaToken";
import { readViewerSettings, type ViewerSettings } from "@/lib/sceneTier";

const fetcher = (url: string) => fetch(url).then((r) => r.json());

class FetchError extends Error {
  constructor(public status: number) {
    super(`HTTP ${status}`);
  }
}

// Sends the token pasted on the upload page, when there is one: a private
// capture answers 404 to anyone but its owner (and eido:admin).
const authFetcher = ([url, token]: [string, string | null]) =>
  fetch(url, { headers: authHeaders(token) }).then((r) => {
    if (!r.ok) throw new FetchError(r.status);
    return r.json();
  });

function Loader() {
  const { progress } = useProgress();
  return (
    <Html center>
      <div className="flex flex-col items-center gap-3">
        <div className="w-48 h-1 bg-white/10 rounded-full overflow-hidden">
          <motion.div
            className="h-full bg-sky-400 rounded-full"
            initial={{ width: 0 }}
            animate={{ width: `${progress}%` }}
          />
        </div>
        <p className="text-slate-400 text-xs">{Math.round(progress)}% loaded</p>
      </div>
    </Html>
  );
}

function MeshModel({ url }: { url: string }) {
  const { scene } = useGLTF(url);
  return (
    <Center>
      <primitive object={scene} />
    </Center>
  );
}

function SplatCloud({ url, meshUrl }: { url: string; meshUrl: string }) {
  const { cloud, error } = useSpz(url);
  if (error) {
    if (!meshUrl) throw new Error("Splat could not be opened.");
    return (
      <>
        <MeshModel url={meshUrl} />
        <Html position={[0, -1, 0]} center>
          <p role="status" className="whitespace-nowrap rounded-md bg-slate-950 px-3 py-1.5 text-xs text-slate-200">
            Showing the mesh because the splat could not be opened.
          </p>
        </Html>
      </>
    );
  }
  if (!cloud) return <Loader />;
  return <SpzPoints cloud={cloud} />;
}

function Scene({ meshUrl, splatUrl, viewer }: { meshUrl: string; splatUrl: string; viewer: ViewerSettings }) {
  return (
    <>
      <hemisphereLight args={["#f0f6ff", "#596076", 1.3]} />
      <directionalLight position={[5, 10, 5]} intensity={1.5} castShadow={viewer.shadows} />
      {splatUrl ? (
        <SplatCloud url={splatUrl} meshUrl={meshUrl} />
      ) : (
        <MeshModel url={meshUrl} />
      )}
      {/* Reduced motion: no auto-rotation and no drift after a drag; the
          viewport stays (sceneTier.js, tool mode). */}
      <OrbitControls
        enableDamping={viewer.damping}
        dampingFactor={0.05}
        minDistance={1.5}
        maxDistance={8}
        autoRotate={viewer.autoRotate}
        autoRotateSpeed={0.5}
      />
    </>
  );
}

class ViewerBoundary extends Component<{ children: ReactNode; retry: () => void }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed ? (
      <ViewerUnavailable
        message="The 3D artifact couldn’t be opened. Try again or use Download to inspect an export."
        retry={this.props.retry}
      />
    ) : this.props.children;
  }
}

function ViewerUnavailable({ message, retry }: { message: string; retry: () => void }) {
  return (
    <div role="alert" className="grid h-full min-h-72 place-content-center px-6 text-center">
      <h2 className="text-lg font-semibold text-white">3D viewer unavailable</h2>
      <p className="mt-2 max-w-sm text-sm leading-relaxed text-slate-300">{message}</p>
      <button type="button" className="mx-auto mt-4 min-h-11 rounded-lg border border-white/15 px-4 text-sm font-semibold text-slate-100 hover:bg-white/10 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-400" onClick={retry}>
        Retry viewer
      </button>
    </div>
  );
}

function CaptureViewer({ meshUrl, splatUrl, viewer }: { meshUrl: string; splatUrl: string; viewer: ViewerSettings }) {
  const [attempt, setAttempt] = useState(0);
  const retry = () => {
    if (meshUrl) useGLTF.clear(meshUrl);
    setAttempt(n => n + 1);
  };
  if (!meshUrl && !splatUrl) {
    return (
      <p role="status" className="grid h-full min-h-72 place-content-center px-6 text-center text-sm text-slate-300">
        There are no 3D artifacts available for this capture yet.
      </p>
    );
  }
  return (
    <ViewerBoundary key={attempt} retry={retry}>
      <Canvas
        camera={{ position: [0, 0, 3], fov: 50 }}
        className="w-full h-full"
        dpr={viewer.dpr}
        shadows={viewer.shadows}
        fallback={
          <ViewerUnavailable message="A compatible WebGL context is required. You can still inspect a downloaded export." retry={retry} />
        }
      >
        <Suspense fallback={<Loader />}>
          <Scene meshUrl={meshUrl} splatUrl={splatUrl} viewer={viewer} />
        </Suspense>
      </Canvas>
    </ViewerBoundary>
  );
}

const FORMATS = ["glb", "spz", "obj", "usdz", "ply"];

const DOWNLOAD_ERRORS: Record<number, string> = {
  401: "Raw formats (.ply, .obj) need you signed in: paste your Janua token on the upload page.",
  402: "Raw formats (.ply, .obj) need a Pro subscription.",
  404: "Capture not found.",
  409: "This capture is still processing.",
};

/**
 * Download an export with the stored token, so the owner of a private capture
 * can download it; a public capture's ungated formats need no token. The API
 * answers with a pre-signed URL; the file is fetched from it and saved through
 * an object URL. The file is held in memory until it is saved.
 */
async function downloadExport(
  captureId: string,
  fmt: string,
  token: string | null,
): Promise<string | null> {
  const meta = await fetch(`/api/v1/export/${captureId}?format=${fmt}`, {
    headers: authHeaders(token),
  });
  if (!meta.ok) return DOWNLOAD_ERRORS[meta.status] ?? `Download failed (HTTP ${meta.status}).`;
  const { download_url } = await meta.json();
  const file = await fetch(download_url);
  if (!file.ok) return `Download failed (HTTP ${file.status}).`;
  const objectUrl = URL.createObjectURL(await file.blob());
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = `eido-${captureId}.${fmt}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000);
  return null;
}

export default function CapturePage() {
  const params = useParams<{ id: string }>();
  // undefined until sessionStorage has been read (client only), so the first
  // request already carries the token when there is one.
  const [token, setToken] = useState<string | null | undefined>(undefined);
  useEffect(() => setToken(getStoredToken()), []);
  const tokenRead = token !== undefined;

  const { data: capture, error, isLoading, mutate } = useSWR(
    params.id && tokenRead ? [`/api/v1/captures/${params.id}`, token] : null,
    authFetcher,
    { shouldRetryOnError: (failure: Error) => !(failure instanceof FetchError && failure.status === 404) },
  );
  const { data: annotations } = useSWR(
    params.id && tokenRead ? [`/api/v1/social/captures/${params.id}/annotations`, token] : null,
    authFetcher
  );
  const { data: embedData } = useSWR(
    capture?.is_public ? `/api/v1/export/${params.id}/embed` : null,
    fetcher
  );

  const [activeTab, setActiveTab] = useState<"viewer" | "info" | "embed" | "dispatch">("viewer");
  const [embedCopied, setEmbedCopied] = useState(false);
  const [likeLoading, setLikeLoading] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  // What this device can draw, from the ecosystem's shared check
  // (lib/sceneTier.js). Read in the browser only; null until then.
  const [viewer, setViewer] = useState<ViewerSettings | null>(null);
  useEffect(() => setViewer(readViewerSettings()), []);

  if (!tokenRead || isLoading) return <CapturePageSkeleton />;
  if (!capture) {
    const status = error instanceof FetchError ? error.status : undefined;
    if (error && status !== 404) {
      return (
        <main className="mx-auto max-w-xl px-5 py-12">
          <Link href="/" className="text-sm text-slate-300 hover:text-white">Capture gallery</Link>
          <h1 className="mt-6 text-xl font-semibold text-white">Couldn’t load the capture</h1>
          <p role="alert" className="mt-2 text-sm text-slate-300">The request failed. Try again to reopen the capture.</p>
          <button
            type="button"
            onClick={() => void mutate()}
            className="mt-4 min-h-11 rounded-lg border border-white/15 px-4 text-sm font-semibold text-slate-100 hover:bg-white/10 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-400"
          >
            Retry capture
          </button>
        </main>
      );
    }
    return <CaptureNotFound hasToken={Boolean(token)} />;
  }

  const download = (fmt: string) => {
    setDownloadError(null);
    downloadExport(params.id, fmt, token ?? null)
      .then(setDownloadError)
      .catch(() => setDownloadError("Download failed."));
  };

  const copyEmbed = () => {
    if (embedData?.iframe_snippet) {
      navigator.clipboard.writeText(embedData.iframe_snippet);
      setEmbedCopied(true);
      setTimeout(() => setEmbedCopied(false), 2000);
    }
  };

  const ECOSYSTEM_TARGETS = [
    { id: "blueprint-harvester", label: "📦 Blueprint Harvester", desc: "Archive to global 3D data lake" },
    { id: "factlas", label: "🌍 Factlas", desc: "Pin to geospatial atlas" },
    { id: "ceq", label: "🧠 CEQ", desc: "Generate marketing renders" },
  ];

  return (
    <div className="min-h-screen flex flex-col">
      {/* Nav */}
      <nav className="flex items-center justify-between px-6 py-4 border-b border-white/5">
        <Link href="/" className="flex items-center gap-2 text-sm text-slate-400 hover:text-white transition-colors">
          <span>←</span> Gallery
        </Link>
        <span
          className="text-xl font-bold"
          style={{
            background: "linear-gradient(135deg,#e2e8f0 0%,#38bdf8 100%)",
            WebkitBackgroundClip: "text",
            WebkitTextFillColor: "transparent",
          }}
        >
          👁 Eido
        </span>
        <div className="flex items-center gap-2">
          {downloadError && <span className="text-[11px] text-rose-400">{downloadError}</span>}
          <button
            type="button"
            onClick={() => download("glb")}
            className="px-3 py-1.5 text-xs rounded-lg bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10 transition-colors"
          >
            ↓ Download
          </button>
        </div>
      </nav>

      <div className="flex flex-1 flex-col md:flex-row md:overflow-hidden">
        {/* 3D Viewer — Left column */}
        <div className="relative h-[min(62vh,38rem)] min-h-80 shrink-0 bg-[#060610] md:h-auto md:min-h-[calc(100vh-4rem)] md:flex-1">
          {viewer?.draw && (
            <CaptureViewer
              key={params.id}
              viewer={viewer}
              meshUrl={capture.mesh_url || ""}
              splatUrl={capture.splat_url || ""}
            />
          )}
          {viewer && !viewer.draw && <NoViewer onFiles={() => setActiveTab("info")} />}

          {/* Floating stat pills */}
          <div className="absolute bottom-4 left-4 flex gap-2 flex-wrap pointer-events-none">
            {capture.gaussian_count && (
              <span className="glass text-[11px] text-sky-300 px-3 py-1 rounded-full">
                {(capture.gaussian_count / 1_000_000).toFixed(2)}M gaussians
              </span>
            )}
            {capture.vertex_count && (
              <span className="glass text-[11px] text-emerald-300 px-3 py-1 rounded-full">
                {(capture.vertex_count / 1_000).toFixed(0)}K vertices
              </span>
            )}
            <span className="glass text-[11px] text-slate-400 px-3 py-1 rounded-full uppercase">
              {capture.mode}
            </span>
          </div>
        </div>

        {/* Sidebar — Right column */}
        <aside className="flex w-full flex-col border-t border-white/5 bg-[#0d0d18] md:w-80 md:border-l md:border-t-0 md:overflow-y-auto">
          {/* Title block */}
          <div className="p-6 border-b border-white/5">
            <h1 className="text-lg font-semibold text-white leading-tight">{capture.title}</h1>
            {capture.description && (
              <p className="text-sm text-slate-400 mt-2">{capture.description}</p>
            )}
            {capture.tags?.length > 0 && (
              <div className="flex flex-wrap gap-1.5 mt-3">
                {capture.tags.map((tag: string) => (
                  <Link key={tag} href={`/?tag=${tag}`}>
                    <span className="text-[11px] px-2 py-0.5 rounded-full bg-sky-950/60 text-sky-400 border border-sky-800/50 hover:bg-sky-900/60 transition-colors">
                      {tag}
                    </span>
                  </Link>
                ))}
              </div>
            )}
            {capture.license && (
              <p className="text-[11px] text-slate-600 mt-3">🔖 {capture.license}</p>
            )}
          </div>

          {/* Tabs */}
          <div className="flex border-b border-white/5 text-xs">
            {(["viewer", "info", "embed", "dispatch"] as const).map((tab) => (
              <button
                key={tab}
                onClick={() => setActiveTab(tab)}
                className={`flex-1 py-3 capitalize transition-colors ${
                  activeTab === tab
                    ? "text-sky-400 border-b-2 border-sky-400"
                    : "text-slate-500 hover:text-slate-300"
                }`}
              >
                {tab}
              </button>
            ))}
          </div>

          {/* Tab content */}
          <div className="flex-1 p-5">
            {activeTab === "viewer" && (
              <div className="space-y-4">
                <div>
                  <p className="text-[11px] text-slate-500 uppercase tracking-wider mb-2">
                    Spatial Annotations ({annotations?.length ?? 0})
                  </p>
                  {annotations?.length === 0 && (
                    <p className="text-xs text-slate-600">No annotations yet. Click to pin a note.</p>
                  )}
                  {annotations?.map((a: any) => (
                    <div key={a.id} className="text-xs text-slate-300 glass px-3 py-2 rounded-lg mb-2">
                      <span className="text-sky-400 font-mono text-[10px]">
                        ({a.x.toFixed(2)}, {a.y.toFixed(2)}, {a.z.toFixed(2)})
                      </span>
                      <p className="mt-0.5">{a.text}</p>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {activeTab === "info" && (
              <div className="space-y-3 text-sm">
                {[
                  ["Mode", capture.mode],
                  ["Status", capture.status],
                  ["Scale", capture.scale_metric],
                  ["Georeferenced", capture.is_georeferenced ? "Yes ✓" : "No"],
                  ["Gaussian Count", capture.gaussian_count?.toLocaleString()],
                  ["Vertex Count", capture.vertex_count?.toLocaleString()],
                ].map(([label, val]) =>
                  val ? (
                    <div key={label} className="flex justify-between">
                      <span className="text-slate-500">{label}</span>
                      <span className="text-slate-200">{val}</span>
                    </div>
                  ) : null
                )}
                <hr className="border-white/5 my-2" />
                <p className="text-slate-500 text-xs">Download formats</p>
                <div className="grid grid-cols-3 gap-1.5">
                  {FORMATS.map((fmt) => (
                    <button
                      key={fmt}
                      type="button"
                      onClick={() => download(fmt)}
                      className="text-center text-[11px] py-1.5 rounded-lg bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10 transition-colors uppercase"
                    >
                      .{fmt}
                    </button>
                  ))}
                </div>
                {downloadError && <p className="text-[11px] text-rose-400">{downloadError}</p>}
              </div>
            )}

            {activeTab === "embed" && (
              <div className="space-y-3">
                <p className="text-xs text-slate-400">
                  Embed this 3D viewer anywhere with an iframe.
                </p>
                {embedData ? (
                  <>
                    <pre className="text-[10px] text-slate-400 glass p-3 rounded-lg overflow-auto whitespace-pre-wrap break-all">
                      {embedData.iframe_snippet}
                    </pre>
                    <button
                      onClick={copyEmbed}
                      className="w-full py-2 text-xs rounded-lg bg-sky-500 hover:bg-sky-400 text-white transition-colors"
                    >
                      {embedCopied ? "✓ Copied!" : "Copy Embed Code"}
                    </button>
                  </>
                ) : (
                  <p className="text-xs text-slate-600">Capture must be public to embed.</p>
                )}
              </div>
            )}

            {activeTab === "dispatch" && !capture.is_public && (
              <p className="text-xs text-slate-400">
                This capture is private. Publish it before sending it to other platforms.
              </p>
            )}

            {activeTab === "dispatch" && capture.is_public && (
              <div className="space-y-3">
                <p className="text-xs text-slate-400">
                  Send this capture to an Eido ecosystem platform.
                </p>
                {ECOSYSTEM_TARGETS.map((t) => (
                  <button
                    key={t.id}
                    className="w-full text-left px-4 py-3 glass rounded-xl hover:border-sky-800/60 transition-all group"
                    onClick={() =>
                      fetch(`/api/v1/handoffs/${params.id}/retry`, {
                        method: "POST",
                        headers: { "Content-Type": "application/json", ...authHeaders(token ?? null) },
                        body: JSON.stringify({ target: t.id }),
                      })
                    }
                  >
                    <p className="text-sm font-medium text-white group-hover:text-sky-400 transition-colors">
                      {t.label}
                    </p>
                    <p className="text-[11px] text-slate-500 mt-0.5">{t.desc}</p>
                  </button>
                ))}
              </div>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}

/** The device cannot draw the 3D view: say so, and point to the capture's files. */
function NoViewer({ onFiles }: { onFiles: () => void }) {
  return (
    <div className="absolute inset-0 flex items-center justify-center p-8">
      <div className="max-w-sm space-y-3 text-center text-sm text-slate-400">
        <p className="text-slate-200">This device cannot draw the 3D view.</p>
        <p>
          Drawing it needs WebGL2 on a graphics processor and enough memory. Here there is no
          WebGL2, only a software renderer, or too little memory. Download the capture to open
          it in another tool.
        </p>
        <button
          type="button"
          onClick={onFiles}
          className="px-3 py-1.5 text-xs rounded-lg bg-white/5 border border-white/10 text-slate-300 hover:bg-white/10 transition-colors"
        >
          Download formats
        </button>
      </div>
    </div>
  );
}

function CaptureNotFound({ hasToken }: { hasToken: boolean }) {
  return (
    <div className="p-8 max-w-md space-y-3 text-sm text-slate-400">
      <p className="text-slate-200">Capture not found.</p>
      {hasToken ? (
        <p>
          It does not exist, or it is private and the token stored in this tab is not its
          owner&apos;s. Tokens expire: if this capture is yours, paste a fresh Janua token on
          the{" "}
          <Link href="/capture/new" className="text-sky-400 hover:text-sky-300">
            upload page
          </Link>{" "}
          and reload this page.
        </p>
      ) : (
        <p>
          It is private, or it does not exist. Private captures are visible only to their
          owner. If this capture is yours, paste your Janua token on the{" "}
          <Link href="/capture/new" className="text-sky-400 hover:text-sky-300">
            upload page
          </Link>{" "}
          in this tab, then reload this page.
        </p>
      )}
    </div>
  );
}

function CapturePageSkeleton() {
  return (
    <div className="min-h-screen flex items-center justify-center bg-[#0a0a0f]">
      <div className="w-16 h-16 border-2 border-sky-400/30 border-t-sky-400 rounded-full animate-spin" />
    </div>
  );
}
