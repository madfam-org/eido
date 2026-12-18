/**
 * EIDO'S SCENE TIER: the ecosystem's one device check for 3D
 * (`@madfam/scene-tier`, solarpunk-foundry `packages/scene-tier`, vendored
 * unedited in `src/vendor/scene-tier/` with its `SOURCE.json`), in TOOL mode.
 * The capture viewer is the product, so a preference never hides it; only what
 * the device can draw decides whether it draws:
 *
 *   still: this device cannot draw the 3D view (no WebGL2, only a software
 *          renderer, or very little memory). The page says so and points to the
 *          capture's files, the viewer's non-3D path.
 *   lite:  pixel ratio 1 and no shadow pass (a phone, or a device known to have
 *          under 4 cores or 4 GB).
 *   full:  everything.
 *
 * Reduced motion stops the auto-rotation and the orbit's damping (the camera's
 * drift after a drag); the viewport stays.
 *
 * Plain JavaScript beside the vendored plain modules, so the web app's Node test
 * runner (`pnpm test`, no build) can import it.
 *
 * @typedef {'still' | 'lite' | 'full'} Capability
 * @typedef {{ draw: boolean, dpr: number | undefined, shadows: boolean, autoRotate: boolean, damping: boolean }} ViewerSettings
 */
import { capabilityTier, readCheapSignals } from "../vendor/scene-tier/core.js";
import { probeWebgl } from "../vendor/scene-tier/browser.js";

/**
 * What this device can draw. Probes WebGL2 once: a context is made and given back.
 * @param {Window} [win]
 * @returns {Capability}
 */
export function deviceCapability(win = window) {
  return capabilityTier({ ...readCheapSignals(win), ...probeWebgl(win.document) });
}

/**
 * How the capture viewer draws, for a capability and today's reduced-motion
 * preference. `dpr: undefined` keeps the canvas default (1 to 2).
 * @param {Capability} capability
 * @param {boolean} reducedMotion
 * @returns {ViewerSettings}
 */
export function viewerSettings(capability, reducedMotion) {
  return {
    draw: capability !== "still",
    dpr: capability === "lite" ? 1 : undefined,
    shadows: capability === "full",
    autoRotate: !reducedMotion,
    damping: !reducedMotion,
  };
}

/**
 * The viewer's settings on this device, now. Call it in the browser only (an
 * effect), never while the page renders on the server.
 * @param {Window} [win]
 * @returns {ViewerSettings}
 */
export function readViewerSettings(win = window) {
  return viewerSettings(deviceCapability(win), readCheapSignals(win).reducedMotion);
}
