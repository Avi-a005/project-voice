import { NextResponse, type NextRequest } from "next/server";

const SESSION_COOKIE = "pv_session";
// Pages that work without a session (sign-in, sign-up, invitations, password reset).
const PUBLIC_PATHS = ["/login", "/signup", "/invite", "/forgot-password", "/reset-password"];

/**
 * Where the browser opens voice WebSockets, besides this host: the same rule as
 * voiceSocketUrl() in lib/voice-client.ts. A configured NEXT_PUBLIC_VOICE_WS_ORIGIN, or
 * the API on 127.0.0.1:8000 when the dashboard runs on port 3000 without the proxy
 * (development), because the Next.js server does not forward WebSockets.
 */
export function voiceSocketOrigin(host: string, configured = process.env.NEXT_PUBLIC_VOICE_WS_ORIGIN): string | null {
  if (configured) return configured.replace(/\/$/, "");
  return host.endsWith(":3000") ? "ws://127.0.0.1:8000" : null;
}

/** Content Security Policy with a fresh nonce per request (inline scripts need it). */
export function contentSecurityPolicy(
  nonce: string,
  host: string,
  dev: boolean,
  secure = true,
  voiceOrigin: string | null = voiceSocketOrigin(host),
): string {
  return [
    "default-src 'self'",
    "script-src 'self' 'nonce-" + nonce + "' 'strict-dynamic'" + (dev ? " 'unsafe-eval'" : ""),
    // Inline style attributes (React styles, the workflow canvas) need 'unsafe-inline'.
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' blob: data:",
    "media-src 'self' blob:",
    "font-src 'self'",
    // Same-origin API calls plus the voice WebSocket on this host.
    "connect-src 'self' " + (secure ? "wss://" : "ws://") + host + (voiceOrigin ? " " + voiceOrigin : ""),
    "worker-src 'self' blob:",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    ...(secure && !dev ? ["upgrade-insecure-requests"] : []),
  ].join("; ");
}

/**
 * Adds the Content Security Policy, and sends visitors without a session cookie
 * to /login. The redirect is a UX convenience only; the API validates every request.
 */
export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  const hasSession = request.cookies.has(SESSION_COOKIE);
  const isPublic = PUBLIC_PATHS.some((p) => pathname === p || pathname.startsWith(p + "/"));

  if (!hasSession && !isPublic) {
    const url = request.nextUrl.clone();
    url.pathname = "/login";
    url.search = pathname === "/" ? "" : "?next=" + encodeURIComponent(pathname + search);
    return NextResponse.redirect(url);
  }

  const nonce = Buffer.from(crypto.randomUUID()).toString("base64");
  const csp = contentSecurityPolicy(
    nonce,
    request.headers.get("host") ?? request.nextUrl.host,
    process.env.NODE_ENV === "development",
    (request.headers.get("x-forwarded-proto") ?? request.nextUrl.protocol.replace(":", "")) === "https",
  );
  const headers = new Headers(request.headers);
  headers.set("x-nonce", nonce);
  headers.set("Content-Security-Policy", csp);
  const response = NextResponse.next({ request: { headers } });
  response.headers.set("Content-Security-Policy", csp);
  return response;
}

export const config = {
  matcher: [
    {
      // Pages only: not the API proxy, Next internals or files with an extension.
      source: "/((?!api|_next/static|_next/image|favicon.ico|.*\\.[a-z0-9]+$).*)",
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
  ],
};
