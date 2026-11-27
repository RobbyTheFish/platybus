/** Helpers for editing project files (no React). */

/** Monaco language of a project file. */
export function languageOf(path: string): string {
  const lower = path.toLowerCase();
  if (lower.endsWith(".sql")) return "sql";
  if (lower.endsWith(".yml") || lower.endsWith(".yaml")) return "yaml";
  if (lower.endsWith(".md")) return "markdown";
  return "plaintext";
}

/** Starter content of a new file, by folder and extension. */
export function starterContent(path: string): string {
  const base = path.split("/").pop() ?? path;
  const stem = base.replace(/\.[^.]+$/, "");
  if (path.startsWith("pipelines/") && /\.ya?ml$/.test(path)) {
    return `name: ${stem}\n# schedule: "0 * * * *"   # cron (UTC); omit to run on demand\ntransform: {}             # build every model, or select: ["staging.*"]\n`;
  }
  if (path.startsWith("models/") && path.endsWith(".sql")) {
    return `-- ${stem}: a model built by the transform engine\nselect 1 as id\n`;
  }
  return "";
}
