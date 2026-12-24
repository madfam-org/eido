import type { Metadata } from "next";
import { Inter } from "next/font/google";
import { sitePreview } from "@/lib/siteMetadata";
import "./globals.css";

const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });

export const metadata: Metadata = {
  title: "Eido — Capture Reality. Command Form.",
  description:
    "Eido is the sovereign optical sensor and spatial gallery of the MADFAM ecosystem. Democratizing reality capture via 3D Gaussian Splatting and LiDAR.",
  ...sitePreview,
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={inter.variable}>
      <body className="bg-[#0a0a0f] text-white antialiased">{children}</body>
    </html>
  );
}
