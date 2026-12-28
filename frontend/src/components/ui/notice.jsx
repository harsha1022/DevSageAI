import { AlertCircle } from "lucide-react";
import { Link } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export function ErrorNotice({ children, className }) {
  return (
    <div
      role="alert"
      className={cn(
        "flex items-start gap-2 rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive",
        className,
      )}
    >
      <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
      <span className="min-w-0 break-words">{children}</span>
    </div>
  );
}

export function NotIndexedNotice({ children }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-md bg-warning/10 px-3 py-2 text-sm text-warning">
      <span>{children}</span>
      <Button asChild size="sm" variant="outline">
        <Link to="/repositories">Go to Repositories</Link>
      </Button>
    </div>
  );
}

export function NoRepositories({ children }) {
  return (
    <div className="mx-auto max-w-lg px-6 py-20">
      <h1 className="text-xl font-semibold tracking-tight">No repositories connected</h1>
      <p className="mt-2 text-sm text-muted-foreground">{children}</p>
      <Button asChild className="mt-5">
        <Link to="/repositories">Go to Repositories</Link>
      </Button>
    </div>
  );
}
