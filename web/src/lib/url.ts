/**
 * The URL when it is an absolute http(s) address, otherwise null. Used for everything
 * that ends up in an `href` or an iframe `src` and comes from configuration.
 */
export function safeHttpUrl(value: string | null | undefined): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:" ? url.toString() : null;
  } catch {
    return null;
  }
}
