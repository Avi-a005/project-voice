import { PRODUCT_NAME } from "@/lib/brand";
import { cn } from "@/lib/utils";

/** Mark: five rising "signal" bars inside a rounded tile. */
export function LogoMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={cn("size-6", className)} aria-hidden>
      <rect width="24" height="24" rx="6" className="fill-text" />
      {[5, 8, 11, 14, 17].map((x, i) => {
        const h = [4, 9, 13, 8, 5][i]!;
        return (
          <rect
            key={x}
            x={x}
            y={12 - h / 2}
            width="2"
            height={h}
            rx="1"
            className={i === 2 ? "fill-signal" : "fill-bg"}
          />
        );
      })}
    </svg>
  );
}

export function Logo({ className }: { className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-2 font-semibold tracking-tight", className)}>
      <LogoMark />
      <span>{PRODUCT_NAME}</span>
    </span>
  );
}
