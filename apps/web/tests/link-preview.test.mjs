// The link preview: the picture and the tags a chat or a social network reads
// when somebody pastes an eido.cam address (src/lib/siteMetadata.js). The tags
// are declared, the file is exactly the approved picture, nothing in the app
// stands between an anonymous request and it, and a page that shows one
// person's capture does not offer the site's picture as its own.
// Runs with Node's built-in test runner: `pnpm test`.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join, relative } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import { capturePreview, PREVIEW_CARD, sitePreview } from "../src/lib/siteMetadata.js";

const require = createRequire(import.meta.url);
const webRoot = join(dirname(fileURLToPath(import.meta.url)), "..");
const APP = join(webRoot, "src", "app");
const CARD_SHA256 = "5dc0e67eac96aef17173a24629088642901c076e4a32e0911626349b90953406";
const cardPath = new URL(PREVIEW_CARD.url).pathname;

const read = (...parts) => readFileSync(join(...parts), "utf8");
const files = (dir) =>
  readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? files(path) : [path];
  });

test("the site declares its preview picture", () => {
  assert.deepEqual(sitePreview.openGraph.images, [
    {
      url: "https://eido.cam/eido-card-v1.png",
      width: 1200,
      height: 630,
      type: "image/png",
      alt: "Eido: capture reality, command form. A camera on a tripod and a vase rebuilt in points.",
    },
  ]);
  assert.equal(sitePreview.twitter.card, "summary_large_image");
  assert.deepEqual(sitePreview.twitter.images, [{ url: PREVIEW_CARD.url, alt: PREVIEW_CARD.alt }]);
  assert.match(read(APP, "layout.tsx"), /export const metadata: Metadata = \{[^;]*\.\.\.sitePreview,[^;]*\};/);
});

test("the file is the approved picture, byte for byte", () => {
  const png = readFileSync(join(webRoot, "public", cardPath));
  assert.equal(
    createHash("sha256").update(png).digest("hex"),
    CARD_SHA256,
    "the picture changed: publish a new one under a new versioned name",
  );
  // The declared size is the file's own (PNG IHDR).
  assert.equal(png.readUInt32BE(16), PREVIEW_CARD.width);
  assert.equal(png.readUInt32BE(20), PREVIEW_CARD.height);
});

test("nothing stands between an anonymous request and the picture", async () => {
  // Public files are served before any page, unless a middleware, a redirect or
  // a base path gets there first. The app has none of them today.
  for (const dir of [webRoot, join(webRoot, "src")]) {
    for (const name of ["middleware.ts", "middleware.js", "middleware.mjs", "proxy.ts", "proxy.js"]) {
      assert.ok(!existsSync(join(dir, name)), `${name} was added: prove here that it lets ${cardPath} through`);
    }
  }
  const config = require(join(webRoot, "next.config.js"));
  assert.equal(config.basePath, undefined);
  assert.equal(config.redirects, undefined, `redirects were added: prove here that they leave ${cardPath} alone`);
  const rewrites = await config.rewrites();
  assert.ok(Array.isArray(rewrites), "rewrites run after public files only when they are a plain list");
  // robots.txt asks fetchers to stay out of these paths; the picture is in none.
  const disallowed = [...read(webRoot, "public", "robots.txt").matchAll(/^Disallow:[ \t]*(\S+)/gim)].map((m) => m[1]);
  assert.deepEqual(disallowed.filter((prefix) => cardPath.startsWith(prefix)), []);
});

test("a page that shows one capture does not offer the site's picture", () => {
  assert.equal(capturePreview.openGraph.images, undefined);
  assert.equal(capturePreview.openGraph.url, undefined, "og:url must not point a capture at the landing");
  assert.deepEqual(capturePreview.twitter, { card: "summary" });

  // Every page with a parameter in its address shows somebody's content and
  // would inherit the root layout's picture: its layout has to opt out.
  const dynamicPages = files(APP)
    .map((path) => relative(APP, path))
    .filter((path) => /\[[^\]]+\].*page\.(t|j)sx?$/.test(path));
  assert.ok(dynamicPages.length > 0, "the capture page is one of them");
  for (const page of dynamicPages) {
    const layout = join(APP, dirname(page), "layout.tsx");
    assert.ok(existsSync(layout), `${page} inherits the site's picture: add a layout with capturePreview`);
    assert.match(readFileSync(layout, "utf8"), /export const metadata: Metadata = \{ \.\.\.capturePreview \};/);
  }
});
