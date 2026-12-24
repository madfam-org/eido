import type { Metadata } from "next";
import { capturePreview } from "@/lib/siteMetadata";

// The page itself is a client component, which cannot export metadata.
export const metadata: Metadata = { ...capturePreview };

export default function CaptureLayout({ children }: { children: React.ReactNode }) {
  return children;
}
