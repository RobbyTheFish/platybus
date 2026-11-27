import Editor, { type OnMount } from "@monaco-editor/react";
import { useEffect, useRef } from "react";

import { monaco } from "../sql/monaco";
import { languageOf } from "./files";
import { defineThemes } from "../sql/themes";
import { cssPx, cssVar } from "../theme/chartTheme";
import { useTheme } from "../theme/context";

/**
 * Monaco editor for a project file (YAML, SQL, Markdown, CSV...). `onSave` runs on
 * Ctrl/Cmd+S. `path` keys the editor model, so undo history is per file.
 */
export default function CodeEditor({
  path,
  value,
  onChange,
  onSave,
  readOnly = false,
  height = "100%",
}: {
  path: string;
  value: string;
  onChange?: (value: string) => void;
  onSave?: () => void;
  readOnly?: boolean;
  height?: number | string;
}) {
  const { theme } = useTheme();
  const saveRef = useRef(onSave);

  useEffect(() => {
    saveRef.current = onSave;
  }, [onSave]);

  useEffect(() => {
    defineThemes(monaco);
    monaco.editor.setTheme(`platybus-${theme}`);
  }, [theme]);

  const onMount: OnMount = (editor, m) => {
    defineThemes(m);
    m.editor.setTheme(`platybus-${theme}`);
    editor.addCommand(m.KeyMod.CtrlCmd | m.KeyCode.KeyS, () => saveRef.current?.());
  };

  return (
    <Editor
      height={height}
      path={path}
      language={languageOf(path)}
      value={value}
      onChange={(v) => onChange?.(v ?? "")}
      onMount={onMount}
      theme={`platybus-${theme}`}
      loading={<div className="skeleton" style={{ height: "100%" }} />}
      options={{
        readOnly,
        minimap: { enabled: false },
        fontSize: cssPx("--editor-font-size", 12),
        lineHeight: Math.round(cssPx("--editor-font-size", 12) * 1.5),
        fontFamily: cssVar("--font-mono") || "ui-monospace, Consolas, monospace",
        lineNumbersMinChars: 3,
        scrollBeyondLastLine: false,
        automaticLayout: true,
        tabSize: 2,
        insertSpaces: true,
        wordWrap: "on",
        renderLineHighlight: "line",
        padding: { top: 6, bottom: 6 },
      }}
    />
  );
}
