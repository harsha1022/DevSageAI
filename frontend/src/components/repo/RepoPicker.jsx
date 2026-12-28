import { Badge } from "@/components/ui/badge";

export function RepoPicker({ label, repos, activeRepo, activeRepoId, onChange }) {
  return (
    <div className="flex min-w-0 items-center gap-2">
      <select
        aria-label={label}
        value={activeRepoId}
        onChange={(e) => onChange(e.target.value)}
        className="select-control font-medium"
      >
        {repos.map((repo) => (
          <option key={repo.repo_id} value={repo.repo_id}>
            {repo.full_name} ({repo.selected_branch})
          </option>
        ))}
      </select>
      {activeRepo?.current_commit_sha ? (
        <span
          className="font-mono text-[13px] text-muted-foreground"
          title={`Indexed commit ${activeRepo.current_commit_sha}`}
        >
          {activeRepo.current_commit_sha.slice(0, 7)}
        </span>
      ) : (
        <Badge variant="warning">Not indexed</Badge>
      )}
    </div>
  );
}
