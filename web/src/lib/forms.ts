/** aria wiring shared by every control inside a `Field`. */
export function fieldAria(id: string, opts: { help?: unknown; error?: unknown; required?: boolean }) {
  const describedBy = [opts.error ? `${id}-error` : null, opts.help ? `${id}-help` : null]
    .filter(Boolean)
    .join(" ");
  return {
    id,
    "aria-describedby": describedBy || undefined,
    "aria-invalid": opts.error ? (true as const) : undefined,
    "aria-required": opts.required ? (true as const) : undefined,
  };
}
