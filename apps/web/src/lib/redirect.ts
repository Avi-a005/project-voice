/**
 * Only allow same-site relative redirects (prevents open redirects via ?next=).
 * Backslashes and control characters are refused too: browsers treat "\" like "/" and
 * drop tabs and newlines from URLs, so "/\t/evil.com" would become "//evil.com".
 */
export function safeNextPath(value: string | null | undefined): string {
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.includes("\\")) {
    return "/";
  }
  for (const char of value) {
    const code = char.charCodeAt(0);
    if (code < 32 || code === 127) return "/";
  }
  return value;
}
