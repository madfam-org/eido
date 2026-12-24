/**
 * EIDO'S LINK PREVIEW: what a chat or a social network shows when somebody
 * pastes an eido.cam address. One definition, read by the root layout (the
 * landing and the site's own pages) and by the capture layout.
 *
 * The picture is `public/eido-card-v1.png`, served as is. Its name carries a
 * version because previews are cached for a long time by whoever fetched them:
 * a new picture gets a new name, never new bytes under the old one.
 *
 * Plain JavaScript, like `sceneTier.js`, so the web app's Node test runner
 * (`pnpm test`, no build) can import it.
 */

export const SITE_URL = "https://eido.cam";

export const PREVIEW_CARD = {
  url: `${SITE_URL}/eido-card-v1.png`,
  width: 1200,
  height: 630,
  type: "image/png",
  alt: "Eido: capture reality, command form. A camera on a tripod and a vase rebuilt in points.",
};

const TITLE = "Eido";
const DESCRIPTION = "Capture Reality. Command Form.";

/**
 * The site's own pages. Every page under the root layout inherits this unless
 * it declares its own `openGraph` and `twitter`.
 * @type {import("next").Metadata}
 */
export const sitePreview = {
  openGraph: {
    title: TITLE,
    description: DESCRIPTION,
    url: SITE_URL,
    siteName: TITLE,
    type: "website",
    images: [PREVIEW_CARD],
  },
  twitter: {
    card: "summary_large_image",
    images: [{ url: PREVIEW_CARD.url, alt: PREVIEW_CARD.alt }],
  },
};

/**
 * A page that shows one person's capture. The site's picture is not a picture
 * of that capture, so it is not offered as one. There is no `url` either:
 * `og:url` names the page a preview is taken from, and naming the landing would
 * send a fetcher there for the site's picture.
 * @type {import("next").Metadata}
 */
export const capturePreview = {
  openGraph: {
    title: TITLE,
    description: DESCRIPTION,
    siteName: TITLE,
    type: "website",
  },
  twitter: { card: "summary" },
};
