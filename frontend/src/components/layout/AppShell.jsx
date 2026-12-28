import {
  BookOpenText,
  Code2,
  FolderGit2,
  LogOut,
  MessageSquareCode,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Sun,
  TerminalSquare,
} from "lucide-react";
import { Suspense, useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { logoutUser } from "@/services/auth";
import { useAuthStore } from "@/store/useAuthStore";
import { useThemeStore } from "@/store/useThemeStore";

const NAV_ITEMS = [
  { to: "/", label: "Repositories", icon: FolderGit2, end: true },
  { to: "/explain", label: "Explain Repo", icon: BookOpenText },
  { to: "/explorer", label: "Explorer", icon: Code2 },
  { to: "/chat", label: "Follow-up Chat", icon: MessageSquareCode },
];

export function AppShell() {
  const navigate = useNavigate();
  const { theme, toggleTheme } = useThemeStore();
  const { user, clearAuth } = useAuthStore();
  const [collapsed, setCollapsed] = useState(false);

  async function handleLogout() {
    try {
      await logoutUser();
    } catch {
      // Clear local session regardless of server response
    } finally {
      clearAuth();
      navigate("/login", { replace: true });
    }
  }

  // One set of controls: a bar above the page on phones, a sidebar from `md` up
  return (
    <div className="flex h-dvh flex-col md:flex-row">
      <aside
        className={cn(
          "flex shrink-0 flex-wrap items-center border-b bg-card md:flex-col md:flex-nowrap md:items-stretch md:border-b-0 md:border-r",
          collapsed ? "md:w-[60px]" : "md:w-56",
        )}
      >
        <div
          className={cn(
            "flex h-14 min-w-0 flex-1 items-center gap-2 px-3 md:flex-none",
            collapsed && "md:justify-center md:px-0",
          )}
        >
          <span
            className={cn(
              "flex min-w-0 flex-1 items-center gap-2 font-semibold tracking-tight",
              collapsed && "md:hidden",
            )}
          >
            <TerminalSquare className="h-5 w-5 shrink-0 text-primary" aria-hidden />
            <span className="truncate">Repo Explainer</span>
          </span>
          <Button
            variant="ghost"
            size="icon"
            className="hidden md:inline-flex"
            onClick={() => setCollapsed((c) => !c)}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {collapsed ? (
              <PanelLeftOpen className="h-4 w-4" />
            ) : (
              <PanelLeftClose className="h-4 w-4" />
            )}
          </Button>
        </div>

        <nav
          className="order-last flex w-full gap-1 px-2 pb-2 md:order-none md:flex-1 md:flex-col"
          aria-label="Primary navigation"
        >
          {NAV_ITEMS.map(({ to, label, icon: Icon, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              title={label}
              aria-label={label}
              className={({ isActive }) =>
                cn(
                  "flex min-w-0 flex-1 flex-col items-center justify-center gap-1 rounded-md px-1 py-1.5 text-[11px] font-medium transition-colors sm:flex-row sm:gap-3 sm:px-3 sm:text-sm md:h-9 md:flex-none",
                  !collapsed && "md:justify-start",
                  isActive
                    ? "bg-primary/10 text-primary"
                    : "text-muted-foreground hover:bg-accent hover:text-foreground",
                )
              }
            >
              <Icon className="h-4 w-4 shrink-0" aria-hidden />
              <span className={cn("truncate", collapsed && "md:hidden")}>
                {label}
              </span>
            </NavLink>
          ))}
        </nav>

        <div
          className={cn(
            "flex items-center gap-1 px-2 md:border-t md:py-2",
            collapsed && "md:flex-col",
          )}
        >
          {user && (
            <span
              className={cn(
                "hidden min-w-0 flex-1 px-1.5 text-[13px] leading-tight",
                !collapsed && "md:block",
              )}
            >
              <span className="block truncate font-medium">{user.name}</span>
              <span className="block truncate text-xs text-muted-foreground" title={user.email}>
                {user.email}
              </span>
            </span>
          )}
          <Button
            variant="ghost"
            size="icon"
            onClick={toggleTheme}
            aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}
            title={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}
          >
            {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </Button>
          <Button
            variant="ghost"
            size="icon"
            onClick={() => void handleLogout()}
            aria-label="Sign out"
            title="Sign out"
          >
            <LogOut className="h-4 w-4" />
          </Button>
        </div>
      </aside>

      <main className="min-h-0 min-w-0 flex-1 overflow-y-auto">
        <Suspense
          fallback={<p className="p-6 text-sm text-muted-foreground">Loading page...</p>}
        >
          <Outlet />
        </Suspense>
      </main>
    </div>
  );
}
