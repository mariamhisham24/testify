import Image from "next/image";

/**
 * Real Testify logo (optimized by optimize_logos.py in project root:
 * trimmed, 192px tall, a few KB). Stacked mark-over-wordmark, so it is
 * sized by height. Black ink version in light mode, white ink version
 * in dark mode — CSS-switched via the dark: variant, so the right one
 * shows before hydration with no flash. One accessible name on the
 * wrapper; the images themselves are decorative duplicates.
 */
export function LogoMark({ size = 28 }: { size?: number }) {
  return (
    <span
      role="img"
      aria-label="Testify"
      className="inline-flex shrink-0"
      style={{ height: size }}
    >
      <Image
        src="/logos/icon-web.png"
        alt=""
        aria-hidden
        width={225}
        height={192}
        style={{ height: size, width: "auto" }}
        className="block dark:hidden"
      />
      <Image
        src="/logos/icon-dark-web.png"
        alt=""
        aria-hidden
        width={225}
        height={192}
        style={{ height: size, width: "auto" }}
        className="hidden dark:block"
      />
    </span>
  );
}

export function TestifyLogo({
  height = 42,
  priority = false,
  className = "",
}: {
  /** Rendered height in px (stacked logo, width follows). */
  height?: number;
  priority?: boolean;
  className?: string;
}) {
  return (
    <span
      role="img"
      aria-label="Testify"
      className={`inline-flex shrink-0 ${className}`}
      style={{ height }}
    >
      <Image
        src="/logos/logo-light-web.png"
        alt=""
        aria-hidden
        width={180}
        height={192}
        priority={priority}
        style={{ height, width: "auto" }}
        className="block dark:hidden"
      />
      <Image
        src="/logos/logo-dark-web.png"
        alt=""
        aria-hidden
        width={182}
        height={192}
        priority={priority}
        style={{ height, width: "auto" }}
        className="hidden dark:block"
      />
    </span>
  );
}
