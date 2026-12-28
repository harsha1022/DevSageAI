import Editor from "@monaco-editor/react";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { formatLines, mapMonacoLanguage } from "@/lib/format";
import { getIndexedFileContent } from "@/services/repositories";
import { useThemeStore } from "@/store/useThemeStore";

const EDITOR_OPTIONS = {
  readOnly: true,
  minimap: { enabled: false },
  fontFamily: "'IBM Plex Mono', ui-monospace, monospace",
  fontSize: 13,
  scrollBeyondLastLine: false,
  automaticLayout: true,
  renderLineHighlight: "none",
};

function defineThemes(monaco) {
  monaco.editor.defineTheme("explainer-dark", {
    base: "vs-dark",
    inherit: true,
    rules: [],
    colors: { "editor.background": "#161f22", "editorLineNumber.foreground": "#6f8087" },
  });
  monaco.editor.defineTheme("explainer-light", {
    base: "vs",
    inherit: true,
    rules: [],
    colors: { "editor.background": "#ffffff", "editorLineNumber.foreground": "#6a7a81" },
  });
}

export function useFileContent(repoId, commitSha, filePath) {
  return useQuery({
    queryKey: ["repo-file-content", repoId, commitSha, filePath],
    queryFn: () => getIndexedFileContent(repoId, filePath),
    enabled: Boolean(repoId && filePath),
    // A file never changes within one commit
    staleTime: Infinity,
  });
}

/** Read-only code with the lines of `source` ({ filePath, startLine, endLine }) marked. */
export function SourceViewer({ repoId, commitSha, source, emptyMessage }) {
  const theme = useThemeStore((state) => state.theme);
  const [editor, setEditor] = useState(null);
  const decorationsRef = useRef(null);
  const fileQuery = useFileContent(repoId, commitSha, source?.filePath);

  useEffect(() => {
    if (!editor || !fileQuery.data) return;
    decorationsRef.current?.clear();
    if (!source?.startLine) {
      editor.setScrollTop(0);
      return;
    }
    const { startLine, endLine } = source;
    decorationsRef.current = editor.createDecorationsCollection([
      {
        range: { startLineNumber: startLine, startColumn: 1, endLineNumber: endLine, endColumn: 1 },
        options: {
          isWholeLine: true,
          className: "cited-line",
          linesDecorationsClassName: "cited-line-edge",
        },
      },
    ]);
    editor.revealLinesInCenterIfOutsideViewport(startLine, endLine);
  }, [editor, source, fileQuery.data]);

  if (!source?.filePath) {
    return <p className="p-4 text-sm text-muted-foreground">{emptyMessage}</p>;
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-baseline justify-between gap-3 border-b px-3 py-2 font-mono text-[13px]">
        <span className="min-w-0 break-all">{source.filePath}</span>
        {source.startLine && (
          <span className="shrink-0 rounded-sm bg-cite px-1 text-cite-foreground">
            {formatLines(source.startLine, source.endLine)}
          </span>
        )}
      </div>
      <div className="min-h-0 flex-1">
        {fileQuery.data ? (
          <Editor
            height="100%"
            language={mapMonacoLanguage(fileQuery.data.language)}
            theme={theme === "dark" ? "explainer-dark" : "explainer-light"}
            value={fileQuery.data.content}
            beforeMount={defineThemes}
            onMount={setEditor}
            options={EDITOR_OPTIONS}
          />
        ) : (
          <p className="p-4 text-sm text-muted-foreground">
            {fileQuery.isError
              ? `This file could not be loaded. ${fileQuery.error.message}`
              : "Loading file..."}
          </p>
        )}
      </div>
    </div>
  );
}
