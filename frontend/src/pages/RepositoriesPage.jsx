import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookOpenText,
  Code2,
  GitBranch,
  MessageSquareCode,
  Plus,
  RefreshCw,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ErrorNotice } from "@/components/ui/notice";
import { formatLanguageLabel } from "@/lib/format";
import {
  connectRepository,
  getRepositoryStatus,
  listBranches,
  listRepositories,
  triggerIndex,
  updateBranch,
} from "@/services/repositories";

const STATUS = {
  ready: { label: "Ready", variant: "success" },
  indexing: { label: "Indexing", variant: "default" },
  failed: { label: "Indexing failed", variant: "destructive" },
  pending: { label: "Not indexed", variant: "warning" },
};

function RepositoryRow({ repo, onChanged }) {
  const [selectedBranch, setSelectedBranch] = useState(repo.selected_branch);

  useEffect(() => {
    setSelectedBranch(repo.selected_branch);
  }, [repo.selected_branch]);

  const statusQuery = useQuery({
    queryKey: ["repo-status", repo.repo_id],
    queryFn: () => getRepositoryStatus(repo.repo_id),
    refetchInterval: (query) => {
      const current = query.state.data?.indexing_status ?? repo.indexing_status;
      return current === "indexing" ? 2000 : false;
    },
  });

  const branchesQuery = useQuery({
    queryKey: ["repo-branches", repo.repo_id],
    queryFn: () => listBranches(repo.repo_id),
    staleTime: 60_000,
  });

  const liveStatus = statusQuery.data?.indexing_status ?? repo.indexing_status;
  const latestJob = statusQuery.data?.latest_job;

  useEffect(() => {
    if (statusQuery.data && statusQuery.data.indexing_status !== repo.indexing_status) {
      onChanged();
    }
  }, [statusQuery.data, repo.indexing_status, onChanged]);

  const branchMutation = useMutation({
    mutationFn: (branch) => updateBranch(repo.repo_id, branch),
    onSuccess: () => onChanged(),
    onError: () => setSelectedBranch(repo.selected_branch),
  });

  const indexMutation = useMutation({
    mutationFn: () => triggerIndex(repo.repo_id, { branch: selectedBranch }),
    onSuccess: () => {
      void statusQuery.refetch();
      onChanged();
    },
  });

  const commitSha = statusQuery.data?.current_commit_sha ?? repo.current_commit_sha;
  const isIndexing = liveStatus === "indexing";
  const languages = Object.entries(repo.languages).sort((x, y) => y[1] - x[1]);
  const actionError = indexMutation.error ?? branchMutation.error ?? statusQuery.error;

  return (
    <li className="py-5">
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0 max-w-[65ch]">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="break-all font-semibold">{repo.full_name}</h2>
            <Badge variant={STATUS[liveStatus]?.variant}>
              {STATUS[liveStatus]?.label ?? liveStatus}
            </Badge>
          </div>
          {repo.description && (
            <p className="mt-0.5 text-sm text-muted-foreground">{repo.description}</p>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {commitSha && (
            <>
              <Button asChild size="sm">
                <Link to={`/explain/${repo.repo_id}`}>
                  <BookOpenText className="h-4 w-4" />
                  Explain
                </Link>
              </Button>
              <Button asChild size="sm" variant="outline">
                <Link to={`/explorer/${repo.repo_id}`}>
                  <Code2 className="h-4 w-4" />
                  Explorer
                </Link>
              </Button>
              <Button asChild size="sm" variant="outline">
                <Link to={`/chat/${repo.repo_id}`}>
                  <MessageSquareCode className="h-4 w-4" />
                  Chat
                </Link>
              </Button>
            </>
          )}
          <Button
            size="sm"
            variant={commitSha ? "ghost" : "default"}
            onClick={() => indexMutation.mutate()}
            disabled={indexMutation.isPending || branchMutation.isPending || isIndexing}
          >
            <RefreshCw className={isIndexing ? "h-4 w-4 animate-spin" : "h-4 w-4"} />
            {isIndexing ? "Indexing..." : commitSha ? "Index again" : "Index Repository"}
          </Button>
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2 text-[13px] text-muted-foreground">
        <span className="flex items-center gap-1.5">
          <GitBranch className="h-3.5 w-3.5" aria-hidden />
          <select
            aria-label={`Select branch for ${repo.full_name}`}
            value={selectedBranch}
            disabled={isIndexing}
            onChange={(e) => {
              const next = e.target.value;
              setSelectedBranch(next);
              branchMutation.mutate(next);
            }}
            className="select-control h-7 max-w-[14rem] px-1.5 text-[13px]"
          >
            {(branchesQuery.data?.length
              ? branchesQuery.data
              : [{ name: repo.selected_branch, protected: false }]
            ).map((branch) => (
              <option key={branch.name} value={branch.name}>
                {branch.name}
              </option>
            ))}
          </select>
        </span>
        {commitSha && (
          <>
            <span>
              Commit <code className="font-mono">{commitSha.slice(0, 7)}</code>
            </span>
            <span>{repo.file_count.toLocaleString()} files</span>
            <span>{repo.chunk_count.toLocaleString()} chunks</span>
          </>
        )}
        {languages.length > 0 && (
          <span>
            {languages.map(([lang, count]) => `${formatLanguageLabel(lang)} ${count}`).join(", ")}
          </span>
        )}
      </div>

      {isIndexing && latestJob && (
        <div className="mt-3 max-w-xl text-[13px]">
          <div className="flex justify-between gap-3">
            <span>{latestJob.message}</span>
            <span className="tabular-nums text-muted-foreground">{latestJob.progress}%</span>
          </div>
          <div
            role="progressbar"
            aria-label={`Indexing ${repo.full_name}`}
            aria-valuenow={latestJob.progress}
            aria-valuemin={0}
            aria-valuemax={100}
            className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-secondary"
          >
            <div
              className="h-full bg-primary transition-[width] duration-500"
              style={{ width: `${Math.min(100, Math.max(0, latestJob.progress))}%` }}
            />
          </div>
        </div>
      )}

      {liveStatus === "failed" && latestJob?.error && (
        <ErrorNotice className="mt-3 max-w-xl">{latestJob.error}</ErrorNotice>
      )}
      {actionError && <ErrorNotice className="mt-3 max-w-xl">{actionError.message}</ErrorNotice>}
    </li>
  );
}

export function RepositoriesPage() {
  const queryClient = useQueryClient();
  const [repoUrl, setRepoUrl] = useState("");
  const [branch, setBranch] = useState("");
  const [formError, setFormError] = useState(null);

  const reposQuery = useQuery({
    queryKey: ["repositories"],
    queryFn: () => listRepositories(1, 50),
  });

  const refreshRepositories = useCallback(
    () => void queryClient.invalidateQueries({ queryKey: ["repositories"] }),
    [queryClient],
  );

  const connectMutation = useMutation({
    mutationFn: connectRepository,
    onSuccess: () => {
      setRepoUrl("");
      setBranch("");
      setFormError(null);
      refreshRepositories();
    },
  });

  function handleConnect(event) {
    event.preventDefault();
    const cleaned = repoUrl.trim();
    if (!cleaned) {
      setFormError("Enter a public GitHub repository URL or owner/repo.");
      return;
    }
    setFormError(null);
    connectMutation.mutate({
      repo_url: cleaned,
      branch: branch.trim() || undefined,
    });
  }

  const connectError =
    formError || (connectMutation.error instanceof Error ? connectMutation.error.message : null);

  return (
    <div className="mx-auto max-w-5xl px-4 py-7 md:px-8">
      <h1 className="text-2xl font-semibold tracking-tight">Repositories</h1>

      <section className="mt-5 rounded-lg border bg-card p-4">
        <h2 className="text-sm font-semibold">Connect Public GitHub Repository</h2>
        <form onSubmit={handleConnect} className="mt-3 flex flex-col gap-2 sm:flex-row">
          <Input
            aria-label="GitHub repository URL"
            placeholder="https://github.com/pallets/flask or pallets/flask"
            value={repoUrl}
            onChange={(e) => setRepoUrl(e.target.value)}
            className="sm:flex-1"
          />
          <Input
            aria-label="Optional branch"
            placeholder="Branch (optional)"
            value={branch}
            onChange={(e) => setBranch(e.target.value)}
            className="sm:w-44"
          />
          <Button type="submit" disabled={connectMutation.isPending}>
            <Plus className="h-4 w-4" />
            {connectMutation.isPending ? "Connecting..." : "Connect"}
          </Button>
        </form>
        {connectError && <ErrorNotice className="mt-3">{connectError}</ErrorNotice>}
      </section>

      <div className="mt-3">
        {reposQuery.isLoading ? (
          <p className="py-6 text-sm text-muted-foreground">Loading connected repositories...</p>
        ) : reposQuery.isError ? (
          <ErrorNotice>{reposQuery.error.message}</ErrorNotice>
        ) : reposQuery.data?.items.length > 0 ? (
          <ul className="divide-y">
            {reposQuery.data.items.map((repo) => (
              <RepositoryRow key={repo.repo_id} repo={repo} onChanged={refreshRepositories} />
            ))}
          </ul>
        ) : (
          <p className="py-6 text-sm text-muted-foreground">
            No repositories connected yet. Connect one above, then index it to explain, browse and
            ask about its code.
          </p>
        )}
      </div>
    </div>
  );
}
