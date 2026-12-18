import Editor from "@monaco-editor/react";
import { useQuery } from "@tanstack/react-query";
import { Code2, FileCode2, FolderGit2, Layers } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { formatLanguageLabel, getRepoUsedLanguages, mapMonacoLanguage } from "@/lib/citations";
import {
  getIndexedFileContent,
  listIndexedFiles,
  listRepositories,
} from "@/services/repositories";
import { useThemeStore } from "@/store/useThemeStore";

export function ExplorerPage() {
  const { repoId: routeRepoId } = useParams();
  const navigate = useNavigate();
  const theme = useThemeStore((state) => state.theme);
  const editorRef = useRef(null);

  const [languageFilter, setLanguageFilter] = useState("");
  const [selectedFilePath, setSelectedFilePath] = useState(null);
  const [activeLineRange, setActiveLineRange] = useState(null);

  const reposQuery = useQuery({
    queryKey: ["repositories"],
    queryFn: () => listRepositories(1, 50),
  });

  const activeRepoId = routeRepoId || reposQuery.data?.items[0]?.repo_id || "";
  const activeRepo = reposQuery.data?.items.find((item) => item.repo_id === activeRepoId);

  const allFilesQuery = useQuery({
    queryKey: ["repo-files-all", activeRepoId],
    queryFn: () => listIndexedFiles(activeRepoId),
    enabled: Boolean(activeRepoId),
  });

  const usedLanguages = getRepoUsedLanguages(activeRepo, allFilesQuery.data);
  const filteredFiles = (allFilesQuery.data ?? []).filter(
    (f) => !languageFilter || f.language === languageFilter,
  );
  const filesQuery = {
    isLoading: allFilesQuery.isLoading,
    data: filteredFiles,
  };

  useEffect(() => {
    if (languageFilter && !usedLanguages.includes(languageFilter)) {
      setLanguageFilter("");
    }
  }, [activeRepoId, languageFilter, usedLanguages]);

  useEffect(() => {
    const firstFile = filteredFiles[0]?.file_path ?? null;
    if (filteredFiles.length > 0) {
      if (!selectedFilePath || !filteredFiles.some((f) => f.file_path === selectedFilePath)) {
        setSelectedFilePath(firstFile);
        setActiveLineRange(null);
      }
    } else {
      setSelectedFilePath(null);
    }
  }, [filteredFiles, selectedFilePath]);

  const fileContentQuery = useQuery({
    queryKey: ["repo-file-content", activeRepoId, selectedFilePath],
    queryFn: () => getIndexedFileContent(activeRepoId, selectedFilePath),
    enabled: Boolean(activeRepoId && selectedFilePath),
  });

  function jumpToLines(startLine, endLine) {
    setActiveLineRange({ start: startLine, end: endLine });
    const editor = editorRef.current;
    if (editor) {
      editor.revealLineInCenter(startLine);
      editor.setSelection({
        startLineNumber: startLine,
        startColumn: 1,
        endLineNumber: endLine,
        endColumn: 1,
      });
    }
  }

  if (reposQuery.isLoading) {
    return <p className="text-sm text-muted-foreground">Loading workspace repositories...</p>;
  }

  if (!reposQuery.data?.items.length) {
    return (
      <Card className="mx-auto max-w-2xl">
        <CardHeader>
          <CardTitle>No Repositories Connected</CardTitle>
          <CardDescription>
            Connect and index a public GitHub repository before exploring files and AST symbols.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Button asChild size="sm">
            <Link to="/repositories">Go to Repositories</Link>
          </Button>
        </CardContent>
      </Card>
    );
  }

  return (
    <div className="flex h-[calc(100vh-7rem)] flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <FolderGit2 className="h-5 w-5 text-primary" />
          <select
            aria-label="Active repository"
            value={activeRepoId}
            onChange={(e) => {
              setSelectedFilePath(null);
              navigate(`/explorer/${e.target.value}`);
            }}
            className="rounded-md border border-input bg-card px-3 py-1.5 text-sm font-medium"
          >
            {reposQuery.data.items.map((repo) => (
              <option key={repo.repo_id} value={repo.repo_id}>
                {repo.full_name} ({repo.selected_branch})
              </option>
            ))}
          </select>

          {activeRepo?.current_commit_sha && (
            <Badge variant="secondary" className="font-mono text-xs">
              @{activeRepo.current_commit_sha.slice(0, 7)}
            </Badge>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {["", ...usedLanguages].map((lang) => (
            <Button
              key={lang || "all"}
              size="sm"
              variant={languageFilter === lang ? "default" : "outline"}
              onClick={() => setLanguageFilter(lang)}
            >
              {lang ? formatLanguageLabel(lang) : "All"}
            </Button>
          ))}
        </div>
      </div>

      <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-12">
        <Card className="flex min-h-0 flex-col lg:col-span-3">
          <CardHeader className="border-b px-4 py-3">
            <CardTitle className="flex items-center gap-2 text-sm">
              <FileCode2 className="h-4 w-4 text-primary" />
              Indexed Files ({filesQuery.data?.length ?? 0})
            </CardTitle>
          </CardHeader>
          <CardContent className="flex-1 overflow-y-auto p-2">
            {filesQuery.isLoading ? (
              <p className="p-2 text-xs text-muted-foreground">Loading files...</p>
            ) : filesQuery.data && filesQuery.data.length > 0 ? (
              <div className="space-y-1">
                {filesQuery.data.map((file) => (
                  <button
                    key={file.file_path}
                    type="button"
                    onClick={() => {
                      setSelectedFilePath(file.file_path);
                      setActiveLineRange(null);
                    }}
                    className={`flex w-full items-center justify-between rounded-md px-2.5 py-1.5 text-left text-xs transition-colors ${
                      selectedFilePath === file.file_path
                        ? "bg-primary/15 text-primary"
                        : "text-muted-foreground hover:bg-accent hover:text-foreground"
                    }`}
                  >
                    <span className="truncate font-mono">{file.file_path}</span>
                    {file.is_test && (
                      <Badge variant="secondary" className="ml-2 shrink-0 text-[10px]">
                        test
                      </Badge>
                    )}
                  </button>
                ))}
              </div>
            ) : (
              <div className="p-3 text-xs text-muted-foreground">
                No indexed files found for this repository. Run indexing from{" "}
                <Link to="/repositories" className="text-primary underline">
                  Repositories
                </Link>
                .
              </div>
            )}
          </CardContent>
        </Card>

        <Card className="flex min-h-0 flex-col lg:col-span-6">
          <CardHeader className="border-b px-4 py-3">
            <div className="flex items-center justify-between">
              <CardTitle className="flex items-center gap-2 font-mono text-xs">
                <Code2 className="h-4 w-4 text-primary" />
                {selectedFilePath || "Select a file"}
              </CardTitle>
              {activeLineRange && (
                <Badge variant="default" className="font-mono text-[11px]">
                  L{activeLineRange.start}-L{activeLineRange.end}
                </Badge>
              )}
            </div>
          </CardHeader>
          <CardContent className="min-h-0 flex-1 p-0">
            {fileContentQuery.data ? (
              <Editor
                height="100%"
                language={mapMonacoLanguage(fileContentQuery.data.language)}
                theme={theme === "dark" ? "vs-dark" : "light"}
                value={fileContentQuery.data.content}
                onMount={(editor) => {
                  editorRef.current = editor;
                }}
                options={{
                  readOnly: true,
                  minimap: { enabled: false },
                  fontSize: 13,
                  scrollBeyondLastLine: false,
                }}
              />
            ) : (
              <div className="flex h-full items-center justify-center p-6 text-sm text-muted-foreground">
                {fileContentQuery.isLoading
                  ? "Loading file source..."
                  : "Select an indexed file from the left sidebar to inspect source code."}
              </div>
            )}
          </CardContent>
        </Card>

        <Card className="flex min-h-0 flex-col lg:col-span-3">
          <CardHeader className="border-b px-4 py-3">
            <CardTitle className="flex items-center gap-2 text-sm">
              <Layers className="h-4 w-4 text-primary" />
              AST Symbols & Chunks
            </CardTitle>
          </CardHeader>
          <CardContent className="flex-1 space-y-4 overflow-y-auto p-3">
            {fileContentQuery.data ? (
              <>
                {fileContentQuery.data.imports.length > 0 && (
                  <div>
                    <h4 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                      Imports ({fileContentQuery.data.imports.length})
                    </h4>
                    <div className="space-y-1">
                      {fileContentQuery.data.imports.map((imp, idx) => (
                        <div
                          key={`${imp}-${idx}`}
                          className="truncate rounded bg-secondary/60 px-2 py-1 font-mono text-[11px]"
                          title={imp}
                        >
                          {imp}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                <div>
                  <h4 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                    Chunks ({fileContentQuery.data.chunks.length})
                  </h4>
                  <div className="space-y-1.5">
                    {fileContentQuery.data.chunks.map((chunk) => (
                      <button
                        key={chunk.chunk_id}
                        type="button"
                        onClick={() => jumpToLines(chunk.start_line, chunk.end_line)}
                        className="w-full rounded-md border bg-background/60 p-2 text-left text-xs transition-colors hover:border-primary/50 hover:bg-accent"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate font-mono font-medium">
                            {chunk.parent_symbol
                              ? `${chunk.parent_symbol}.${chunk.symbol_name}`
                              : chunk.symbol_name}
                          </span>
                          <Badge variant="secondary" className="shrink-0 text-[10px]">
                            {chunk.symbol_type}
                          </Badge>
                        </div>
                        <div className="mt-1 flex items-center justify-between font-mono text-[11px] text-muted-foreground">
                          <span>
                            L{chunk.start_line}–L{chunk.end_line}
                          </span>
                          <span>#{chunk.content_hash.slice(0, 7)}</span>
                        </div>
                      </button>
                    ))}
                  </div>
                </div>
              </>
            ) : (
              <p className="text-xs text-muted-foreground">
                Extracted classes, functions, methods, and imports appear here.
              </p>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
