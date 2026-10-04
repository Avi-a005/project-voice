import type { Metadata } from "next";
import { JetBrains_Mono, Manrope } from "next/font/google";
import { headers } from "next/headers";
import type { ReactNode } from "react";

import { PRODUCT_NAME, PRODUCT_TAGLINE } from "@/lib/brand";
import { THEME_INIT_SCRIPT } from "@/lib/theme";
import "./globals.css";
import { Providers } from "./providers";

const manrope = Manrope({ subsets: ["latin"], variable: "--font-manrope", display: "swap" });
const jetbrains = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-jetbrains",
  display: "swap",
});

export const metadata: Metadata = {
  title: { default: PRODUCT_NAME, template: "%s · " + PRODUCT_NAME },
  description: PRODUCT_TAGLINE,
};

export default async function RootLayout({ children }: { children: ReactNode }) {
  // Per-request nonce from src/proxy.ts (Content Security Policy).
  const nonce = (await headers()).get("x-nonce") ?? undefined;
  return (
    <html
      lang="en"
      className={manrope.variable + " " + jetbrains.variable}
      suppressHydrationWarning
    >
      <head>
        <script nonce={nonce} dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
