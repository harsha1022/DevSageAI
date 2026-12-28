import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MessageSquareCode, RefreshCw, Sparkles } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { RepoPicker } from "@/components/repo/RepoPicker";
import { SourceViewer } from "@/components/repo/SourceViewer";
import { Button } from "@/components/ui/button";
import { ErrorNotice, NoRepositories, NotIndexedNotice } from "@/components/ui/notice";
import { useActiveRepo } from "@/hooks/useActiveRepo";
import { CitationList, StructuredSectionContent } from "@/lib/citations";
import { explainRepository, getRepositoryExplanation } from "@/services/repositories";
import { useThemeStore } from "@/store/useThemeStore";

const MERMAID_COLORS = {
  dark: {
    darkMode: true,
    background: "#161f22",
    primaryColor: "#223135",
    primaryTextColor: "#e7eeef",
    primaryBorderColor: "#6fc7ca",
    lineColor: "#93a5ab",
    secondaryColor: "#2a3437",
    tertiaryColor: "#1b2629",
    edgeLabelBackground: "#161f22",
  },
  light: {
    background: "#ffffff",
    primaryColor: "#e8f0f2",
    primaryTextColor: "#15252e",
    primaryBorderColor: "#0c5b69",
    lineColor: "#51626a",
    secondaryColor: "#eef3f4",
    tertiaryColor: "#f5f8f9",
    edgeLabelBackground: "#ffffff",
  },
};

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

function removeStrayMermaidErrors() {
  document.querySelectorAll('[id^="dmermaid"]').forEach((el) => el.remove());
}

function MermaidDiagram({ chart, theme }) {
  const renderId = useId().replace(/[^A-Za-z0-9]/g, "_");
  const [svg, setSvg] = useState("");
  const [renderFailed, setRenderFailed] = useState(false);

  useEffect(() => {
    let active = true;
    setRenderFailed(false);
    setSvg("");

    async function renderChart() {
      try {
        // Mermaid is by far the largest dependency, so it loads only when a diagram is shown
        const { default: mermaid } = await import("mermaid");
        if (!active) return;
        mermaid.initialize({
          startOnLoad: false,
          theme: "base",
          themeVariables: {
            ...MERMAID_COLORS[theme === "dark" ? "dark" : "light"],
            fontFamily: "'IBM Plex Sans Variable', system-ui, sans-serif",
          },
          securityLevel: "strict",
          suppressErrorRendering: true,
        });
        const result = await mermaid.render(`mermaid_${renderId}`, sanitizeMermaidChart(chart));
        if (!active) return;
        if (!result?.svg || result.svg.includes("Syntax error in text")) {
          setRenderFailed(true);
        } else {
          setSvg(result.svg);
        }
      } catch {
        if (active) setRenderFailed(true);
      } finally {
        // A cancelled run must not remove the element that its replacement is drawing in
        if (active) removeStrayMermaidErrors();
      }
    }

    void renderChart();
    return () => {
      active = false;
      removeStrayMermaidErrors();
    };
  }, [chart, renderId, theme]);

  if (svg) {
    return (
      <div
        className="overflow-x-auto rounded-md border bg-card p-4 [&_svg]:mx-auto [&_svg]:h-auto [&_svg]:min-w-[480px]"
        dangerouslySetInnerHTML={{ __html: svg }}
      />
    );
  }
  if (!renderFailed) {
    return <p className="text-sm text-muted-foreground">Drawing diagram...</p>;
  }
  return (
    <div data-testid="mermaid-fallback" className="space-y-1.5">
      <p className="text-sm text-muted-foreground">
        This diagram could not be drawn. Its Mermaid source:
      </p>
      <pre className="overflow-x-auto rounded-md bg-secondary p-3 font-mono text-[13px]">
        {chart}
      </pre>
    </div>
  );
}

export function ExplainPage() {
  const navigate = useNavigate();
  const { repos, activeRepo, activeRepoId, isLoading, error } = useActiveRepo();

  if (isLoading) {
    return <p className="p-6 text-sm text-muted-foreground">Loading repositories...</p>;
  }
  if (error) return <ErrorNotice className="m-6">{error.message}</ErrorNotice>;
  if (repos.length === 0) {
    return (
      <NoRepositories>
        Connect and index a public GitHub repository, then generate its explanation here.
      </NoRepositories>
    );
  }
  return (
    <RepoExplanation
      // Per-repository state: a selected file or a running request must not carry over
      key={activeRepoId}
      repo={activeRepo}
      repoId={activeRepoId}
      picker={
        <RepoPicker
          label="Repository to explain"
          repos={repos}
          activeRepo={activeRepo}
          activeRepoId={activeRepoId}
          onChange={(id) => navigate(`/explain/${id}`)}
        />
      }
    />
  );
}

function RepoExplanation({ repo, repoId, picker }) {
  const queryClient = useQueryClient();
  const theme = useThemeStore((state) => state.theme);
  const [selectedSource, setSelectedSource] = useState(null);
  const commitSha = repo?.current_commit_sha;
  const explanationKey = ["repo-explanation", repoId, commitSha];

  const explanationQuery = useQuery({
    queryKey: explanationKey,
    queryFn: () => getRepositoryExplanation(repoId),
    enabled: Boolean(commitSha),
    retry: false,
  });

  const explainMutation = useMutation({
    mutationFn: (force) => explainRepository(repoId, force),
    onSuccess: (data) => queryClient.setQueryData(explanationKey, data),
  });

  const explanation = explanationQuery.data ?? null;
  const notGeneratedYet = explanationQuery.error?.status === 404;
  const errorMessage =
    explainMutation.error?.message ||
    (notGeneratedYet ? null : explanationQuery.error?.message) ||
    null;

  return (
    <div className="mx-auto max-w-[1500px] px-4 py-5 md:px-6">
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        {picker}
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant={explanation ? "outline" : "default"}
            onClick={() => explainMutation.mutate(Boolean(explanation))}
            disabled={!commitSha || explainMutation.isPending}
          >
            {explanation || explainMutation.isPending ? (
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
          <Button asChild size="sm" variant={explanation ? "default" : "outline"}>
            <Link to={`/chat/${repoId}`}>
              <MessageSquareCode className="h-4 w-4" />
              Ask Follow-up Questions
            </Link>
          </Button>
        </div>
      </div>

      <div className="space-y-3">
        {!commitSha && (
          <NotIndexedNotice>
            Index this repository first, so its source files and README are available.
          </NotIndexedNotice>
        )}
        {errorMessage && <ErrorNotice>{errorMessage}</ErrorNotice>}
      </div>

      {explanation ? (
        <div className="grid gap-x-8 gap-y-6 xl:grid-cols-[minmax(0,1fr)_minmax(0,44%)]">
          <article className="min-w-0">
            <nav
              aria-label="Explanation sections"
              className="sticky top-0 z-10 -mx-1 flex gap-1 overflow-x-auto bg-background px-1 py-2"
            >
              {explanation.sections.map((section, idx) => (
                <a
                  key={section.key}
                  href={`#section-${section.key}`}
                  className="shrink-0 rounded px-2 py-1 text-[13px] text-muted-foreground hover:bg-accent hover:text-foreground"
                >
                  {idx + 1}. {section.title}
                </a>
              ))}
            </nav>

            {explanation.sections.map((section) => (
              <section
                key={section.key}
                id={`section-${section.key}`}
                className="max-w-[78ch] scroll-mt-12 space-y-4 border-t py-6 first-of-type:border-t-0 first-of-type:pt-3"
              >
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <h2 className="text-xl font-semibold tracking-tight">{section.title}</h2>
                  {section.rejected_citations_count > 0 && (
                    <span className="text-[13px] text-warning">
                      {section.rejected_citations_count === 1
                        ? "1 citation could not be verified"
                        : `${section.rejected_citations_count} citations could not be verified`}
                    </span>
                  )}
                </div>

                <StructuredSectionContent
                  content={section.content}
                  citations={section.citations}
                  onSelectCitation={setSelectedSource}
                  diagram={
                    section.mermaid_diagram && (
                      <MermaidDiagram chart={section.mermaid_diagram} theme={theme} />
                    )
                  }
                />
                <CitationList
                  citations={section.citations}
                  onSelectCitation={setSelectedSource}
                />
              </section>
            ))}

            <p className="border-t py-4 text-[13px] text-muted-foreground">
              Written by {explanation.model} for commit{" "}
              <code className="font-mono">{explanation.commit_sha.slice(0, 7)}</code>
            </p>
          </article>

          <aside
            aria-label="Cited source"
            className={
              selectedSource
                ? "sticky bottom-0 h-[45dvh] overflow-hidden rounded-md border bg-card xl:top-5 xl:h-[calc(100dvh-2.5rem)]"
                : "hidden h-[calc(100dvh-2.5rem)] overflow-hidden rounded-md border bg-card xl:sticky xl:top-5 xl:block"
            }
          >
            <SourceViewer
              repoId={repoId}
              commitSha={commitSha}
              source={selectedSource}
              emptyMessage="Select a highlighted citation to read the lines it refers to."
            />
          </aside>
        </div>
      ) : (
        commitSha && (
          <div className="max-w-xl py-14">
            {explanationQuery.isLoading ? (
              <p className="text-sm text-muted-foreground">Loading saved explanation...</p>
            ) : explainMutation.isPending ? (
              <>
                <h1 className="text-xl font-semibold tracking-tight">Writing the explanation</h1>
                <p className="mt-2 text-sm text-muted-foreground">
                  All six sections appear here when the last one is finished. This page can stay in
                  the background.
                </p>
              </>
            ) : (
              <>
                <h1 className="text-xl font-semibold tracking-tight">No explanation yet</h1>
                <p className="mt-2 text-sm text-muted-foreground">
                  Generate one to get six sections: overview, tech stack, architecture with a
                  diagram, workflows, APIs and main functions. Each claim links to the code behind
                  it, and the result is saved for this commit.
                </p>
              </>
            )}
          </div>
        )
      )}
    </div>
  );
}
