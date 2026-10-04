import type { ReactNode } from "react";

import { Logo } from "@/components/logo";
import { PRODUCT_TAGLINE } from "@/lib/brand";

export default function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <div className="grid min-h-dvh lg:grid-cols-[1fr_minmax(420px,44%)]">
      <main className="flex flex-col px-6 py-8 sm:px-12">
        <Logo />
        <div className="flex flex-1 items-center">
          <div className="mx-auto w-full max-w-sm py-12">{children}</div>
        </div>
      </main>
      <aside className="relative hidden overflow-hidden border-l border-border bg-surface-2 lg:block">
        <SignalField />
        <div className="absolute inset-x-12 bottom-12">
          <p className="max-w-sm text-xl font-semibold leading-snug tracking-tight">
            {PRODUCT_TAGLINE}
          </p>
          <p className="mt-3 font-mono text-xs uppercase tracking-widest text-muted">
            Self-hosted · Provider-agnostic · API-first
          </p>
        </div>
      </aside>
    </div>
  );
}

/** Decorative field of signal bars (static SVG, no data). */
function SignalField() {
  const bars = Array.from({ length: 48 }, (_, i) => {
    const h = 18 + Math.round(Math.abs(Math.sin(i * 0.55) * Math.cos(i * 0.21)) * 160);
    return { x: 24 + i * 14, h };
  });
  return (
    <svg className="absolute inset-0 size-full" viewBox="0 0 700 520" preserveAspectRatio="xMidYMid slice" aria-hidden>
      {bars.map(({ x, h }, i) => (
        <rect
          key={x}
          x={x}
          y={210 - h / 2}
          width="5"
          height={h}
          rx="2.5"
          className={i % 9 === 4 ? "fill-signal" : "fill-border-strong"}
          opacity={i % 9 === 4 ? 1 : 0.7}
        />
      ))}
    </svg>
  );
}
