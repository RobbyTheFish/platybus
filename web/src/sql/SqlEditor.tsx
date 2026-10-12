import Editor, { type OnMount } from "@monaco-editor/react";
import { useEffect, useRef } from "react";

import type { TableDetail } from "../api/types";
import { cssPx, cssVar } from "../theme/chartTheme";
import { useTheme } from "../theme/context";
import { completionEntries, type CompletionKind } from "./completion";
import { monaco, type Monaco } from "./monaco";

// Completion reads the latest catalog through this module-level reference, so the
// provider is registered once for all editor instances.
let catalog: TableDetail[] = [];
let completionRegistered = false;

function kindOf(m: Monaco, kind: CompletionKind) {
  const K = m.languages.CompletionItemKind;
  return { keyword: K.Keyword, schema: K.Module, table: K.Struct, column: K.Field, function: K.Function }[kind];
}

function registerCompletion(m: Monaco) {
  if (completionRegistered) return;
  completionRegistered = true;
  m.languages.registerCompletionItemProvider("sql", {
    triggerCharacters: ["."],
    provideCompletionItems(model, position) {
      const word = model.getWordUntilPosition(position);
      const range = {
        startLineNumber: position.lineNumber,
        endLineNumber: position.lineNumber,
        startColumn: word.startColumn,
        endColumn: word.endColumn,
      };
      const before = model.getValueInRange({
        startLineNumber: position.lineNumber,
        startColumn: 1,
        endLineNumber: position.lineNumber,
        endColumn: position.column,
      });
      const suggestions = completionEntries(catalog, before).map((e, i) => ({
        label: e.label,
        kind: kindOf(m, e.kind),
        detail: e.detail,
        insertText: e.insertText ?? e.label,
        range,
        sortText: `${["column", "table", "schema", "function", "keyword"].indexOf(e.kind)}${String(i).padStart(5, "0")}`,
      }));
      return { suggestions };
    },
  });
}

/** Monaco themes derived from the app's CSS tokens. */
function defineThemes(m: Monaco) {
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

export function SqlEditor({
  value,
  onChange,
  onRun,
  tables,
  onSelectionChange,
  height = "100%",
}: {
  value: string;
  onChange: (value: string) => void;
  /** Called with the selected text, or the whole script when nothing is selected. */
  onRun: (sql: string) => void;
  tables: TableDetail[];
  /** Currently selected text ("" when nothing is selected). */
  onSelectionChange?: (text: string) => void;
  height?: number | string;
}) {
  const { theme } = useTheme();
  const runRef = useRef(onRun);
  const selectionRef = useRef(onSelectionChange);

  useEffect(() => {
    runRef.current = onRun;
    selectionRef.current = onSelectionChange;
  }, [onRun, onSelectionChange]);

  useEffect(() => {
    catalog = tables;
  }, [tables]);

  useEffect(() => {
    defineThemes(monaco);
    monaco.editor.setTheme(`platybus-${theme}`);
  }, [theme]);

  const onMount: OnMount = (editor, m) => {
    editor.onDidChangeCursorSelection(() => {
      const selection = editor.getSelection();
      const model = editor.getModel();
      selectionRef.current?.(selection && model ? model.getValueInRange(selection) : "");
    });
    registerCompletion(m);
    defineThemes(m);
    m.editor.setTheme(`platybus-${theme}`);
    editor.addCommand(m.KeyMod.CtrlCmd | m.KeyCode.Enter, () => {
      const selection = editor.getSelection();
      const model = editor.getModel();
      const selected = selection && model ? model.getValueInRange(selection) : "";
      runRef.current(selected.trim() ? selected : editor.getValue());
    });
    editor.focus();
  };

  return (
    <Editor
      height={height}
      defaultLanguage="sql"
      value={value}
      onChange={(v) => onChange(v ?? "")}
      onMount={onMount}
      theme={`platybus-${theme}`}
      loading={<div className="skeleton" style={{ height: "100%" }} />}
      options={{
        minimap: { enabled: false },
        fontSize: cssPx("--editor-font-size", 12),
        lineHeight: Math.round(cssPx("--editor-font-size", 12) * 1.5),
        fontFamily: cssVar("--font-mono") || "ui-monospace, Consolas, monospace",
        lineNumbersMinChars: 3,
        scrollBeyondLastLine: false,
        automaticLayout: true,
        tabSize: 2,
        wordWrap: "on",
        renderLineHighlight: "line",
        padding: { top: 6, bottom: 6 },
        suggest: { showWords: false },
        quickSuggestions: { other: true, comments: false, strings: false },
      }}
    />
  );
}
