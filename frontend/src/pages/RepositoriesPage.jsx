import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  BookOpenText,
  Code2,
  FolderGit2,
  GitBranch,
  GitCommitHorizontal,
  MessageSquareCode,
  Play,
  Plus,
  RefreshCw,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  connectRepository,
  getRepositoryStatus,
  listBranches,
  listRepositories,
  triggerIndex,
  updateBranch,
} from "@/services/repositories";

function statusVariant(status) {
  if (status === "ready") return "success";
  if (status === "indexing") return "default";
  if (status === "failed") return "destructive";
  return "warning";
}

function RepositoryCard({ repo, onChanged }) {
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
  });

  const indexMutation = useMutation({
    mutationFn: () => triggerIndex(repo.repo_id, { branch: selectedBranch }),
    onSuccess: () => {
      void statusQuery.refetch();
      onChanged();
    },
  });

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-start">
          <div className="space-y-1">
            <div className="flex items-center gap-2">
              <FolderGit2 className="h-4 w-4 text-primary" />
              <CardTitle className="text-base">{repo.full_name}</CardTitle>
              <Badge variant={statusVariant(liveStatus)}>{liveStatus}</Badge>
            </div>
            <CardDescription>
              {repo.description || "No repository description provided."}
            </CardDescription>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant="outline"
              onClick={() => void statusQuery.refetch()}
              disabled={statusQuery.isFetching}
            >
              <RefreshCw
                className={statusQuery.isFetching ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"}
              />
              Refresh
            </Button>
            <Button
              size="sm"
              onClick={() => indexMutation.mutate()}
              disabled={indexMutation.isPending || liveStatus === "indexing"}
            >
              <Play className="h-3.5 w-3.5" />
              {liveStatus === "indexing" ? "Indexing..." : "Index Repository"}
            </Button>
            <Button asChild size="sm" variant="secondary">
              <Link to={`/explain/${repo.repo_id}`}>
                <BookOpenText className="h-3.5 w-3.5" />
                Explain
              </Link>
            </Button>
            <Button asChild size="sm" variant="outline">
              <Link to={`/explorer/${repo.repo_id}`}>
                <Code2 className="h-3.5 w-3.5" />
                Explorer
              </Link>
            </Button>
            <Button asChild size="sm" variant="outline">
              <Link to={`/chat/${repo.repo_id}`}>
                <MessageSquareCode className="h-3.5 w-3.5" />
                Chat
              </Link>
            </Button>
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
          <div className="flex items-center gap-1.5">
            <GitBranch className="h-3.5 w-3.5" />
            <span>Branch:</span>
            <select
              aria-label={`Select branch for ${repo.full_name}`}
              value={selectedBranch}
              onChange={(e) => {
                const next = e.target.value;
                setSelectedBranch(next);
                branchMutation.mutate(next);
              }}
              className="rounded border border-input bg-background px-2 py-0.5 text-xs text-foreground"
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
          </div>

          <div className="flex items-center gap-1.5">
            <GitCommitHorizontal className="h-3.5 w-3.5" />
            <span>
              Commit:{" "}
              <code className="font-mono text-foreground">
                {statusQuery.data?.current_commit_sha?.slice(0, 7) ||
                  repo.current_commit_sha?.slice(0, 7) ||
                  "not indexed"}
              </code>
            </span>
          </div>

          <span>Files: {repo.file_count}</span>
          <span>Chunks: {repo.chunk_count}</span>
        </div>

        {Object.keys(repo.languages).length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {Object.entries(repo.languages).map(([lang, count]) => (
              <Badge key={lang} variant="secondary" className="font-mono text-[11px]">
                {lang}: {count}
              </Badge>
            ))}
          </div>
        )}

        {latestJob && (liveStatus === "indexing" || liveStatus === "failed") && (
          <div className="rounded-md border bg-background/60 p-2.5 text-xs">
            <div className="flex items-center justify-between">
              <span className="font-medium">{latestJob.message}</span>
              <span className="font-mono text-muted-foreground">{latestJob.progress}%</span>
            </div>
            <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-secondary">
              <div
                className="h-full bg-primary transition-all"
                style={{ width: `${Math.min(100, Math.max(0, latestJob.progress))}%` }}
              />
            </div>
            {latestJob.error && <p className="mt-1.5 text-destructive">{latestJob.error}</p>}
          </div>
        )}

        {(indexMutation.error || branchMutation.error) && (
          <p className="text-xs text-destructive">
            {indexMutation.error instanceof Error
              ? indexMutation.error.message
              : branchMutation.error instanceof Error
                ? branchMutation.error.message
                : "Repository action failed"}
          </p>
        )}
      </CardContent>
    </Card>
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

  const connectMutation = useMutation({
    mutationFn: connectRepository,
    onSuccess: () => {
      setRepoUrl("");
      setBranch("");
      setFormError(null);
      void queryClient.invalidateQueries({ queryKey: ["repositories"] });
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
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Repositories</h1>
        <p className="text-sm text-muted-foreground">
          Connect public GitHub repositories, choose a branch, and index source code with
          Tree-sitter AST parsing.
        </p>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Connect Public GitHub Repository</CardTitle>
          <CardDescription>
            Accepts <code>https://github.com/owner/repo</code> or <code>owner/repo</code>. Local
            filesystem paths and arbitrary clone URLs are rejected.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleConnect} className="flex flex-col gap-3 sm:flex-row">
            <Input
              aria-label="GitHub repository URL"
              placeholder="https://github.com/pallets/flask"
              value={repoUrl}
              onChange={(e) => setRepoUrl(e.target.value)}
              className="flex-1"
            />
            <Input
              aria-label="Optional branch"
              placeholder="Branch (optional)"
              value={branch}
              onChange={(e) => setBranch(e.target.value)}
              className="sm:w-48"
            />
            <Button type="submit" disabled={connectMutation.isPending}>
              <Plus className="h-4 w-4" />
              {connectMutation.isPending ? "Connecting..." : "Connect"}
            </Button>
          </form>

          {connectError && (
            <div
              role="alert"
              className="mt-3 flex items-center gap-2 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive"
            >
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{connectError}</span>
            </div>
          )}
        </CardContent>
      </Card>

      {reposQuery.isLoading ? (
        <Card>
          <CardContent className="p-6 text-sm text-muted-foreground">
            Loading connected repositories...
          </CardContent>
        </Card>
      ) : reposQuery.isError ? (
        <Card className="border-destructive/40 bg-destructive/10">
          <CardContent className="p-4 text-sm text-destructive">
            {reposQuery.error instanceof Error
              ? reposQuery.error.message
              : "Failed to load repositories"}
          </CardContent>
        </Card>
      ) : reposQuery.data && reposQuery.data.items.length > 0 ? (
        <div className="space-y-4">
          {reposQuery.data.items.map((repo) => (
            <RepositoryCard
              key={repo.repo_id}
              repo={repo}
              onChanged={() => void queryClient.invalidateQueries({ queryKey: ["repositories"] })}
            />
          ))}
        </div>
      ) : (
        <Card>
          <CardContent className="p-8 text-center text-sm text-muted-foreground">
            No repositories connected yet. Connect a public GitHub repository above to start
            indexing.
          </CardContent>
        </Card>
      )}
    </div>
  );
}
