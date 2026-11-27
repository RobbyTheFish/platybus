import { cssVar } from "../theme/chartTheme";
import type { Monaco } from "./monaco";

/** Monaco themes derived from the app's CSS tokens. */
export function defineThemes(m: Monaco) {
  const color = (name: string, fallback: string) => cssVar(name) || fallback;
  for (const mode of ["light", "dark"] as const) {
    // tokens of the *current* document theme are read; each theme is (re)defined on switch
    if (document.documentElement.dataset.theme !== mode) continue;
    m.editor.defineTheme(`platybus-${mode}`, {
      base: mode === "dark" ? "vs-dark" : "vs",
      inherit: true,
      rules: [],
      colors: {
        "editor.background": color("--surface", mode === "dark" ? "#1a1a19" : "#fcfcfb"),
        "editor.foreground": color("--text", mode === "dark" ? "#ffffff" : "#0b0b0b"),
        "editorLineNumber.foreground": color("--chart-label", "#898781"),
        "editorGutter.background": color("--surface", mode === "dark" ? "#1a1a19" : "#fcfcfb"),
        "editor.lineHighlightBackground": color("--surface-2", mode === "dark" ? "#232322" : "#f0efec"),
      },
    });
  }
}
