import { useQuery } from "@tanstack/react-query";
import { useParams } from "react-router-dom";

import { listRepositories } from "@/services/repositories";

/** The repository named in the URL, or else the first indexed one. */
export function useActiveRepo() {
  const { repoId: routeRepoId } = useParams();
  const reposQuery = useQuery({
    queryKey: ["repositories"],
    queryFn: () => listRepositories(1, 50),
  });

  const repos = reposQuery.data?.items ?? [];
  const activeRepoId =
    routeRepoId || repos.find((r) => r.current_commit_sha)?.repo_id || repos[0]?.repo_id || "";

  return {
    repos,
    activeRepoId,
    activeRepo: repos.find((r) => r.repo_id === activeRepoId),
    isLoading: reposQuery.isLoading,
    error: reposQuery.error,
  };
}
