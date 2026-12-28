import { TerminalSquare } from "lucide-react";

export function AuthLayout({ title, description, footer, children }) {
  return (
    <main className="flex min-h-full justify-center px-5 py-12 sm:items-center">
      <div className="w-full max-w-sm">
        <TerminalSquare className="h-8 w-8 text-primary" aria-hidden />
        <h1 className="mt-5 text-2xl font-semibold tracking-tight">{title}</h1>
        <p className="mt-2 text-sm text-muted-foreground">{description}</p>
        <div className="mt-7">{children}</div>
        <p className="mt-6 text-sm text-muted-foreground">{footer}</p>
      </div>
    </main>
  );
}
