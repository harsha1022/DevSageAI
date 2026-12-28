import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { RepoPicker } from "@/components/repo/RepoPicker";
import { SourceViewer, useFileContent } from "@/components/repo/SourceViewer";
import { Button } from "@/components/ui/button";
import { ErrorNotice, NoRepositories } from "@/components/ui/notice";
import { useActiveRepo } from "@/hooks/useActiveRepo";
import { formatLanguageLabel, getRepoUsedLanguages, splitPath, symbolPath } from "@/lib/format";
import { cn } from "@/lib/utils";
import { listIndexedFiles } from "@/services/repositories";

export function ExplorerPage() {
  const navigate = useNavigate();
  const { repos, activeRepo, activeRepoId, isLoading, error } = useActiveRepo();

  if (isLoading) {
    return <p className="p-6 text-sm text-muted-foreground">Loading repositories...</p>;
  }
  if (error) return <ErrorNotice className="m-6">{error.message}</ErrorNotice>;
  if (repos.length === 0) {
    return (
      <NoRepositories>
        Connect and index a public GitHub repository, then browse its files and symbols here.
      </NoRepositories>
    );
  }
  return (
    <RepoFiles
      key={activeRepoId}
      repo={activeRepo}
      repoId={activeRepoId}
      picker={
        <RepoPicker
          label="Active repository"
          repos={repos}
          activeRepo={activeRepo}
          activeRepoId={activeRepoId}
          onChange={(id) => navigate(`/explorer/${id}`)}
        />
      }
    />
  );
}

function RepoFiles({ repo, repoId, picker }) {
  const [languageFilter, setLanguageFilter] = useState("");
  const [source, setSource] = useState(null);
  const commitSha = repo?.current_commit_sha;

  const filesQuery = useQuery({
    queryKey: ["repo-files-all", repoId, commitSha],
    queryFn: () => listIndexedFiles(repoId),
    enabled: Boolean(repoId),
  });

  const usedLanguages = getRepoUsedLanguages(repo, filesQuery.data);
  const files = useMemo(
    () => (filesQuery.data ?? []).filter((f) => !languageFilter || f.language === languageFilter),
    [filesQuery.data, languageFilter],
  );
  const folders = useMemo(() => {
    const byFolder = new Map();
    for (const file of files) {
      const { folder } = splitPath(file.file_path);
      byFolder.set(folder, [...(byFolder.get(folder) ?? []), file]);
    }
    return [...byFolder];
  }, [files]);

  // Falls back to the first file when a filter hides the selected one
  const selected = useMemo(() => {
    if (files.some((f) => f.file_path === source?.filePath)) return source;
    return files.length > 0 ? { filePath: files[0].file_path } : null;
  }, [files, source]);
  const contentQuery = useFileContent(repoId, commitSha, selected?.filePath);
  const file = contentQuery.data;

  return (
    <div className="flex flex-col lg:h-full">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b px-4 py-3">
        {picker}
        <div className="flex flex-wrap gap-1" role="group" aria-label="Filter by language">
          {["", ...usedLanguages].map((lang) => (
            <Button
              key={lang || "all"}
              size="sm"
              variant={languageFilter === lang ? "secondary" : "ghost"}
              aria-pressed={languageFilter === lang}
              onClick={() => setLanguageFilter(lang)}
            >
              {lang ? formatLanguageLabel(lang) : "All"}
            </Button>
          ))}
        </div>
      </div>

      <div className="grid min-h-0 flex-1 lg:grid-cols-[minmax(210px,1fr)_minmax(0,3fr)_minmax(210px,1fr)]">
        <section
          aria-label="Indexed files"
          className="max-h-60 overflow-y-auto border-b p-2 lg:max-h-none lg:border-b-0 lg:border-r"
        >
          {filesQuery.isLoading ? (
            <p className="p-2 text-sm text-muted-foreground">Loading files...</p>
          ) : filesQuery.isError ? (
            <ErrorNotice>{filesQuery.error.message}</ErrorNotice>
          ) : files.length === 0 ? (
            <p className="p-2 text-sm text-muted-foreground">
              No indexed files.{" "}
              <Link to="/repositories" className="text-primary underline underline-offset-2">
                Index this repository
              </Link>{" "}
              to browse it.
            </p>
          ) : (
            folders.map(([folder, folderFiles]) => (
              <div key={folder} className="mb-2">
                {folder && (
                  <p className="break-all px-2 py-1 font-mono text-xs text-muted-foreground">
                    {folder}
                  </p>
                )}
                {folderFiles.map((item) => (
                  <button
                    key={item.file_path}
                    type="button"
                    title={item.file_path}
                    aria-current={selected?.filePath === item.file_path || undefined}
                    onClick={() => setSource({ filePath: item.file_path })}
                    className={cn(
                      "flex w-full items-baseline justify-between gap-2 rounded px-2 py-1 text-left font-mono text-[13px]",
                      folder && "pl-4",
                      selected?.filePath === item.file_path
                        ? "bg-primary/10 text-primary"
                        : "hover:bg-accent",
                    )}
                  >
                    <span className="truncate">{splitPath(item.file_path).name}</span>
                    {item.is_test && (
                      <span className="shrink-0 font-sans text-xs text-muted-foreground">test</span>
                    )}
                  </button>
                ))}
              </div>
            ))
          )}
        </section>

        <section aria-label="Source code" className="h-[60dvh] min-w-0 bg-card lg:h-auto">
          <SourceViewer
            repoId={repoId}
            commitSha={commitSha}
            source={selected}
            emptyMessage="Files appear here once this repository is indexed."
          />
        </section>

        <section
          aria-label="Chunks and imports"
          className="space-y-5 overflow-y-auto border-t p-3 lg:border-l lg:border-t-0"
        >
          {file && (
            <>
              <div>
                <h2 className="mb-1 px-2 text-sm font-semibold">
                  Chunks{" "}
                  <span className="font-normal text-muted-foreground">{file.chunks.length}</span>
                </h2>
                {file.chunks.map((chunk) => {
                  const active =
                    selected?.startLine === chunk.start_line && selected?.endLine === chunk.end_line;
                  return (
                    <button
                      key={chunk.chunk_id}
                      type="button"
                      onClick={() =>
                        setSource({
                          filePath: file.file_path,
                          startLine: chunk.start_line,
                          endLine: chunk.end_line,
                        })
                      }
                      className={cn(
                        "block w-full rounded px-2 py-1.5 text-left",
                        active ? "bg-cite text-cite-foreground" : "hover:bg-accent",
                      )}
                    >
                      <span className="block break-all font-mono text-[13px]">
                        {symbolPath(chunk)}
                      </span>
                      <span className={cn("text-xs", !active && "text-muted-foreground")}>
                        {chunk.symbol_type}, {chunk.start_line}-{chunk.end_line}
                      </span>
                    </button>
                  );
                })}
              </div>

              {file.imports.length > 0 && (
                <div>
                  <h2 className="mb-1 px-2 text-sm font-semibold">
                    Imports{" "}
                    <span className="font-normal text-muted-foreground">{file.imports.length}</span>
                  </h2>
                  <ul className="space-y-1 px-2 font-mono text-xs text-muted-foreground">
                    {file.imports.map((imp, idx) => (
                      <li key={`${imp}-${idx}`} className="truncate" title={imp}>
                        {imp}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  );
}
