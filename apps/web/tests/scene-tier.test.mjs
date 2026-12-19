// The capture viewer's device check: the ecosystem's shared scene tier
// (`@madfam/scene-tier`), vendored unedited in src/vendor/scene-tier/ and asked
// in tool mode by src/lib/sceneTier.js. The copy matches its SOURCE.json; the
// tool-mode answers on fake devices; nobody else in the web app probes WebGL or
// reads the device by hand. Runs with Node's built-in test runner: `pnpm test`.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import { deviceCapability, readViewerSettings, viewerSettings } from "../src/lib/sceneTier.js";

const webRoot = join(dirname(fileURLToPath(import.meta.url)), "..");
const SRC = join(webRoot, "src");
const VENDOR = join(SRC, "vendor", "scene-tier");

/** A WebGL2 context backed by a GPU, as far as the shared probe asks; `renderer` is its unmasked name. */
const context = (renderer) => ({
  getParameter: () => renderer,
  getExtension: (name) => (name === "WEBGL_debug_renderer_info" && renderer ? { UNMASKED_RENDERER_WEBGL: 1 } : null),
});

/** A fake window: `gl` is "gpu", "software" (refused with the performance caveat), "swiftshader" or "none". */
function fakeWindow({ gl = "gpu", nav, media } = {}) {
  const canvas = {
    getContext: (kind, attrs) => {
      if (kind !== "webgl2" || gl === "none") return null;
      if (gl === "software") return attrs?.failIfMajorPerformanceCaveat ? null : context(null);
      return context(gl === "swiftshader" ? "ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero)))" : "ANGLE (Intel, Iris)");
    },
  };
  return {
    navigator: nav ?? { userAgent: "Mozilla/5.0 (X11; Linux x86_64) Chrome/131.0 Safari/537.36", hardwareConcurrency: 8 },
    matchMedia: (query) => ({ matches: media?.[query] === true }),
    document: { createElement: () => canvas },
  };
}

const files = (dir) =>
  readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? files(path) : [path];
  });

test("the shared scene tier is vendored unedited (SOURCE.json)", () => {
  const source = JSON.parse(readFileSync(join(VENDOR, "SOURCE.json"), "utf8"));
  assert.equal(source.package, "@madfam/scene-tier");
  assert.equal(source.dirty, false);
  assert.match(source.commit, /^[0-9a-f]{40}$/);
  for (const [name, digest] of Object.entries(source.files)) {
    const actual = createHash("sha256").update(readFileSync(join(VENDOR, name))).digest("hex");
    assert.equal(actual, digest, `${name} was edited: re-run the foundry's vendor-scene-tier.sh instead`);
  }
  assert.deepEqual(readdirSync(VENDOR).filter((n) => n !== "SOURCE.json").sort(), Object.keys(source.files).sort());
});

test("tool mode: what the device can draw, whatever it prefers today", () => {
  assert.equal(deviceCapability(fakeWindow()), "full", "a desktop with a GPU");
  assert.equal(deviceCapability(fakeWindow({ gl: "none" })), "still", "no WebGL2");
  assert.equal(deviceCapability(fakeWindow({ gl: "software" })), "still", "only a software context");
  assert.equal(deviceCapability(fakeWindow({ gl: "swiftshader" })), "still", "a renderer that names a CPU");
  assert.equal(deviceCapability(fakeWindow({ nav: { userAgent: "Mozilla/5.0 (Linux; Android 14; Pixel 8) Mobile", hardwareConcurrency: 8 } })), "lite", "a phone");
  assert.equal(deviceCapability(fakeWindow({ nav: { userAgent: "Mozilla/5.0 (X11; Linux x86_64) Chrome/131.0", deviceMemory: 1 } })), "still", "under 2 GB");
  assert.equal(deviceCapability(fakeWindow({ nav: { userAgent: "Mozilla/5.0 (X11; Linux x86_64) Firefox/133.0" } })), "full", "unknowns never demote");
  const media = { "(prefers-reduced-motion: reduce)": true, "(prefers-reduced-data: reduce)": true };
  assert.equal(deviceCapability(fakeWindow({ media })), "full", "a preference never hides the viewer");
});

test("what the viewer does on each tier", () => {
  assert.deepEqual(viewerSettings("full", false), { draw: true, dpr: undefined, shadows: true, autoRotate: true, damping: true });
  assert.deepEqual(viewerSettings("lite", false), { draw: true, dpr: 1, shadows: false, autoRotate: true, damping: true });
  assert.equal(viewerSettings("still", false).draw, false);
  // reduced motion stops the rotation and the drift, and never the drawing
  assert.deepEqual(viewerSettings("full", true), { draw: true, dpr: undefined, shadows: true, autoRotate: false, damping: false });
  const reduced = readViewerSettings(fakeWindow({ media: { "(prefers-reduced-motion: reduce)": true } }));
  assert.equal(reduced.draw, true);
  assert.equal(reduced.autoRotate, false);
  assert.equal(readViewerSettings(fakeWindow({ gl: "none" })).draw, false);
});

test("sceneTier.js is the only device check in the web app", () => {
  // Nobody else probes WebGL, picks a quality from the pointer or the memory,
  // or reads reduced motion or Save-Data by hand. An exemption carries its
  // reason; one that no longer matches fails.
  const EXEMPT = {};
  const adHoc = /getContext\(\s*['"]webgl|failIfMajorPerformanceCaveat|matchMedia\(\s*['"]\((?:prefers-reduced-(?:motion|data)|pointer:\s*coarse)|connection\??\.saveData|deviceMemory|hardwareConcurrency/;
  const found = files(SRC)
    .filter((path) => /\.(t|j)sx?$/.test(path) && !path.startsWith(VENDOR))
    .filter((path) => adHoc.test(readFileSync(path, "utf8").replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, "")))
    .map((path) => relative(SRC, path));
  assert.deepEqual(found.filter((path) => EXEMPT[path] === undefined), []);
  for (const path of Object.keys(EXEMPT)) assert.ok(found.includes(path), `stale exemption: ${path}`);
  const page = readFileSync(join(SRC, "app", "capture", "[id]", "page.tsx"), "utf8");
  assert.match(page, /readViewerSettings\(\)/, "the capture page asks the shared check");
  assert.match(page, /\{viewer\?\.draw && \(/, "and mounts the canvas only when the device can draw");
  assert.match(page, /dpr=\{viewer\.dpr\}/);
  assert.match(page, /autoRotate=\{viewer\.autoRotate\}/);
});
