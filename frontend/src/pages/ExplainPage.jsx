import Editor from "@monaco-editor/react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  BookOpenText,
  Code2,
  FileCode2,
  FolderGit2,
  MessageSquareCode,
  RefreshCw,
  Sparkles,
} from "lucide-react";
import mermaid from "mermaid";
import { useEffect, useId, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { StructuredSectionContent, mapMonacoLanguage } from "@/lib/citations";
import {
  explainRepository,
  getIndexedFileContent,
  getRepositoryExplanation,
  listRepositories,
} from "@/services/repositories";
import { useThemeStore } from "@/store/useThemeStore";

function sanitizeMermaidChart(chart) {
  if (!chart) return "";
  // Quote unquoted edge labels like -->|Calls make_prediction()| so parentheses don't fail parsing
  return chart
    .replace(/\r/g, "")
    .replace(/(-->|-\.->|==>)\s*\|([^|"\n][^|\n]*?)\|/g, (_m, arrow, label) => {
      const cleaned = label.trim().replace(/"/g, "'");
      return `${arrow}|"${cleaned}"|`;
    });
}

function removeStrayMermaidErrors(renderId) {
  if (typeof document === "undefined") return;
  document.getElementById(`dmermaid_${renderId}`)?.remove();
  document.querySelectorAll('[id^="dmermaid"]').forEach((el) => el.remove());
}

function MermaidDiagram({ chart, theme }) {
  const renderId = useId().replace(/:/g, "_");
  const [svg, setSvg] = useState("");
  const [renderFailed, setRenderFailed] = useState(false);

  useEffect(() => {
    let active = true;
    setRenderFailed(false);
    setSvg("");

    async function renderChart() {
      const preparedChart = sanitizeMermaidChart(chart);
      try {
        mermaid.initialize({
          startOnLoad: false,
          theme: theme === "dark" ? "dark" : "default",
          securityLevel: "strict",
          suppressErrorRendering: true,
        });
        const result = await mermaid.render(`mermaid_${renderId}`, preparedChart);
        removeStrayMermaidErrors(renderId);
        if (active && result?.svg) {
          if (result.svg.includes("Syntax error in text")) {
            setRenderFailed(true);
          } else {
            setSvg(result.svg);
          }
        }
      } catch {
        removeStrayMermaidErrors(renderId);
        if (active) {
          setRenderFailed(true);
        }
      }
    }

    if (chart) {
      void renderChart();
    }
    return () => {
      active = false;
      removeStrayMermaidErrors(renderId);
    };
  }, [chart, renderId, theme]);

  if (svg && !renderFailed) {
    return (
      <div
        className="overflow-x-auto rounded-md border bg-background/80 p-3"
        dangerouslySetInnerHTML={{ __html: svg }}
      />
    );
  }

  return (
    <div data-testid="mermaid-fallback" className="space-y-1.5">
      <p className="text-xs text-muted-foreground">
        Diagram preview unavailable; showing Mermaid source:
      </p>
      <pre className="overflow-x-auto rounded-md border bg-secondary/40 p-3 font-mono text-xs">
        {chart}
      </pre>
    </div>
  );
}

export function ExplainPage() {
  const { repoId: routeRepoId } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const theme = useThemeStore((state) => state.theme);
  const editorRef = useRef(null);

  const [selectedSource, setSelectedSource] = useState(null);

  const reposQuery = useQuery({
    queryKey: ["repositories"],
    queryFn: () => listRepositories(1, 50),
  });

  const indexedRepos = (reposQuery.data?.items ?? []).filter((r) => Boolean(r.current_commit_sha));
  const activeRepoId =
    routeRepoId || indexedRepos[0]?.repo_id || reposQuery.data?.items[0]?.repo_id || "";
  const activeRepo = reposQuery.data?.items.find((r) => r.repo_id === activeRepoId);

  const explanationQuery = useQuery({
    queryKey: ["repo-explanation", activeRepoId],
    queryFn: () => getRepositoryExplanation(activeRepoId),
    enabled: Boolean(activeRepoId && activeRepo?.current_commit_sha),
    retry: false,
  });

  const explainMutation = useMutation({
    mutationFn: ({ repoId, force }) => explainRepository(repoId, force),
    onSuccess: (data) => {
      queryClient.setQueryData(["repo-explanation", activeRepoId], data);
    },
  });

  const sourceFileQuery = useQuery({
    queryKey: ["explain-source-file", activeRepoId, selectedSource?.filePath],
    queryFn: () => getIndexedFileContent(activeRepoId, selectedSource.filePath),
    enabled: Boolean(activeRepoId && selectedSource?.filePath),
  });

  useEffect(() => {
    if (selectedSource && sourceFileQuery.data && editorRef.current) {
      editorRef.current.revealLineInCenter(selectedSource.startLine);
      editorRef.current.setSelection({
        startLineNumber: selectedSource.startLine,
        startColumn: 1,
        endLineNumber: selectedSource.endLine,
        endColumn: 1,
      });
    }
  }, [selectedSource, sourceFileQuery.data]);

  if (reposQuery.isLoading) {
    return <p className="text-sm text-muted-foreground">Loading repositories...</p>;
  }

  if (!reposQuery.data?.items.length) {
    return (
      <Card className="mx-auto max-w-2xl">
        <CardHeader>
          <CardTitle>No Repositories Connected</CardTitle>
          <CardDescription>
            Connect and index a public GitHub repository before generating an explanation.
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

  const explanation = explainMutation.data ?? explanationQuery.data ?? null;
  const notGeneratedYet =
    explanationQuery.isError && explanationQuery.error?.status === 404 && !explainMutation.data;
  const errorMessage =
    (explainMutation.error instanceof Error ? explainMutation.error.message : null) ||
    (!notGeneratedYet && explanationQuery.error instanceof Error
      ? explanationQuery.error.message
      : null);

  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <FolderGit2 className="h-5 w-5 text-primary" />
          <select
            aria-label="Repository to explain"
            value={activeRepoId}
            onChange={(e) => {
              setSelectedSource(null);
              navigate(`/explain/${e.target.value}`);
            }}
            className="rounded-md border border-input bg-card px-3 py-1.5 text-sm font-medium"
          >
            {reposQuery.data.items.map((repo) => (
              <option key={repo.repo_id} value={repo.repo_id}>
                {repo.full_name} ({repo.selected_branch})
              </option>
            ))}
          </select>

          {activeRepo?.current_commit_sha ? (
            <Badge variant="secondary" className="font-mono text-xs">
              @{activeRepo.current_commit_sha.slice(0, 7)}
            </Badge>
          ) : (
            <Badge variant="warning">Not indexed</Badge>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            onClick={() =>
              explainMutation.mutate({
                repoId: activeRepoId,
                force: Boolean(explanation),
              })
            }
            disabled={!activeRepo?.current_commit_sha || explainMutation.isPending}
          >
            {explanation ? (
              <RefreshCw className={explainMutation.isPending ? "h-4 w-4 animate-spin" : "h-4 w-4"} />
            ) : (
              <Sparkles className="h-4 w-4" />
            )}
            {explainMutation.isPending
              ? "Explaining (6 sections)..."
              : explanation
                ? "Regenerate Explanation"
                : "Generate Explanation"}
          </Button>

          <Button asChild size="sm" variant="secondary">
            <Link to={`/chat/${activeRepoId}`}>
              <MessageSquareCode className="h-4 w-4" />
              Ask Follow-up Questions
            </Link>
          </Button>
        </div>
      </div>

      {!activeRepo?.current_commit_sha && (
        <Card className="border-amber-500/40 bg-amber-500/10">
          <CardContent className="flex items-center justify-between p-4 text-sm text-amber-300">
            <span>Index this repository first so its source files and README are available.</span>
            <Button asChild size="sm" variant="outline">
              <Link to="/repositories">Go to Repositories</Link>
            </Button>
          </CardContent>
        </Card>
      )}

      {errorMessage && (
        <div
          role="alert"
          className="flex items-center gap-2 rounded-md border border-destructive/40 bg-destructive/10 px-4 py-3 text-sm text-destructive"
        >
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{errorMessage}</span>
        </div>
      )}

      {explanationQuery.isLoading && !explanation ? (
        <Card>
          <CardContent className="p-6 text-sm text-muted-foreground">
            Loading saved repository explanation...
          </CardContent>
        </Card>
      ) : !explanation ? (
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base">
              <BookOpenText className="h-4 w-4 text-primary" />
              No Explanation Generated Yet
            </CardTitle>
            <CardDescription>
              Click <strong>Generate Explanation</strong> to produce six grounded sections
              (Overview, Tech Stack, Architecture with Mermaid diagram, Workflows, APIs, and Main
              Functions) saved in MongoDB for this commit.
            </CardDescription>
          </CardHeader>
        </Card>
      ) : (
        <div className="grid gap-5 lg:grid-cols-12">
          <div className="space-y-4 lg:col-span-7">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
              <span>
                Explained commit{" "}
                <code className="font-mono">{explanation.commit_sha.slice(0, 7)}</code>
              </span>
              <span>
                {explanation.provider} · {explanation.model}
              </span>
            </div>

            <div className="flex flex-wrap gap-1.5 rounded-md border bg-card/60 p-2">
              {explanation.sections.map((section, idx) => (
                <a
                  key={`nav-${section.key}`}
                  href={`#section-${section.key}`}
                  className="rounded px-2.5 py-1 text-xs font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                >
                  {idx + 1}. {section.title}
                </a>
              ))}
            </div>

            {explanation.sections.map((section, idx) => (
              <Card key={section.key} id={`section-${section.key}`}>
                <CardHeader className="pb-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Badge variant="secondary" className="font-mono text-[11px]">
                        Step {idx + 1}
                      </Badge>
                      <CardTitle className="text-base">{section.title}</CardTitle>
                    </div>
                    <div className="flex items-center gap-1.5">
                      {section.citations.length > 0 && (
                        <Badge variant="outline" className="font-mono text-[11px]">
                          {section.citations.length} citations
                        </Badge>
                      )}
                      {section.rejected_citations_count > 0 && (
                        <Badge variant="warning" className="text-[11px]">
                          {section.rejected_citations_count} unverified stripped
                        </Badge>
                      )}
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="space-y-3 text-sm">
                  {section.mermaid_diagram && (
                    <MermaidDiagram chart={section.mermaid_diagram} theme={theme} />
                  )}

                  <StructuredSectionContent
                    content={section.content}
                    citations={section.citations}
                    onSelectCitation={setSelectedSource}
                    stripMermaid={Boolean(section.mermaid_diagram)}
                  />

                  {section.citations.length > 0 && (
                    <div className="flex flex-wrap gap-1.5 border-t pt-2">
                      {section.citations.map((cit, idx) => (
                        <button
                          key={`${section.key}-${cit.file_path}-${cit.start_line}-${idx}`}
                          type="button"
                          onClick={() =>
                            setSelectedSource({
                              filePath: cit.file_path,
                              startLine: cit.start_line,
                              endLine: cit.end_line,
                            })
                          }
                          className="inline-flex items-center gap-1 rounded border border-primary/30 bg-primary/10 px-2 py-0.5 font-mono text-[11px] text-primary hover:bg-primary/20"
                        >
                          <FileCode2 className="h-3 w-3" />
                          <span>
                            {cit.file_path}:{cit.start_line}
                            {cit.end_line !== cit.start_line ? `-${cit.end_line}` : ""}
                          </span>
                        </button>
                      ))}
                    </div>
                  )}
                </CardContent>
              </Card>
            ))}
          </div>

          <Card className="flex h-[38rem] flex-col lg:sticky lg:top-20 lg:col-span-5">
            <CardHeader className="border-b px-4 py-3">
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="flex items-center gap-2 font-mono text-xs">
                  <Code2 className="h-4 w-4 text-primary" />
                  {selectedSource ? selectedSource.filePath : "Cited Source Viewer"}
                </CardTitle>
                {selectedSource && (
                  <Badge variant="default" className="font-mono text-[11px]">
                    L{selectedSource.startLine}-L{selectedSource.endLine}
                  </Badge>
                )}
              </div>
            </CardHeader>
            <CardContent className="min-h-0 flex-1 p-0">
              {selectedSource ? (
                sourceFileQuery.data ? (
                  <Editor
                    height="100%"
                    language={mapMonacoLanguage(sourceFileQuery.data.language)}
                    theme={theme === "dark" ? "vs-dark" : "light"}
                    value={sourceFileQuery.data.content}
                    onMount={(editor) => {
                      editorRef.current = editor;
                      editor.revealLineInCenter(selectedSource.startLine);
                      editor.setSelection({
                        startLineNumber: selectedSource.startLine,
                        startColumn: 1,
                        endLineNumber: selectedSource.endLine,
                        endColumn: 1,
                      });
                    }}
                    options={{
                      readOnly: true,
                      minimap: { enabled: false },
                      fontSize: 12,
                      scrollBeyondLastLine: false,
                    }}
                  />
                ) : (
                  <p className="p-4 text-xs text-muted-foreground">
                    {sourceFileQuery.isLoading ? "Loading file..." : "Unable to load source file."}
                  </p>
                )
              ) : (
                <div className="flex h-full items-center justify-center p-6 text-center text-xs text-muted-foreground">
                  Click any file citation in the explanation sections to inspect the exact lines in
                  Monaco Editor.
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  );
}
