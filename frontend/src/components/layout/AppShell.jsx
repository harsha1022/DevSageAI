import {
  Activity,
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
import { useState } from "react";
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
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);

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

  return (
    <div className="flex min-h-screen flex-col bg-background text-foreground">
      <header className="sticky top-0 z-30 flex h-14 items-center justify-between border-b bg-card/80 px-4 backdrop-blur">
        <div className="flex items-center gap-3">
          <Button
            variant="ghost"
            size="icon"
            onClick={() => setSidebarCollapsed((c) => !c)}
            aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {sidebarCollapsed ? (
              <PanelLeftOpen className="h-4 w-4" />
            ) : (
              <PanelLeftClose className="h-4 w-4" />
            )}
          </Button>
          <div className="flex items-center gap-2">
            <div className="flex h-8 w-8 items-center justify-center rounded-md bg-primary/15 text-primary">
              <TerminalSquare className="h-4 w-4" />
            </div>
            <div>
              <span className="text-sm font-semibold tracking-tight">Repo Explainer</span>
              <span className="ml-2 rounded bg-secondary px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                v0.2
              </span>
            </div>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {user && (
            <div className="hidden items-center gap-2 rounded-md border px-2.5 py-1 text-xs text-muted-foreground sm:flex">
              <Activity className="h-3.5 w-3.5 text-primary" />
              <span className="font-medium text-foreground">{user.name}</span>
              <span className="text-muted-foreground">({user.email})</span>
            </div>
          )}
          <Button
            variant="outline"
            size="icon"
            onClick={toggleTheme}
            aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}
          >
            {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => void handleLogout()}
            aria-label="Sign out"
          >
            <LogOut className="h-4 w-4" />
            <span className="hidden sm:inline">Sign out</span>
          </Button>
        </div>
      </header>

      <div className="flex flex-1">
        <aside
          className={cn(
            "border-r bg-card/40 transition-all duration-150",
            sidebarCollapsed ? "w-16" : "w-56",
          )}
        >
          <nav className="flex flex-col gap-1 p-2" aria-label="Primary navigation">
            {NAV_ITEMS.map(({ to, label, icon: Icon, end }) => (
              <NavLink
                key={to}
                to={to}
                end={end}
                className={({ isActive }) =>
                  cn(
                    "flex items-center gap-3 rounded-md px-3 py-2 text-sm font-medium transition-colors",
                    isActive
                      ? "bg-primary/15 text-primary"
                      : "text-muted-foreground hover:bg-accent hover:text-foreground",
                    sidebarCollapsed && "justify-center px-2",
                  )
                }
                title={sidebarCollapsed ? label : undefined}
              >
                <Icon className="h-4 w-4 shrink-0" />
                {!sidebarCollapsed && <span>{label}</span>}
              </NavLink>
            ))}
          </nav>
        </aside>

        <main className="flex-1 overflow-y-auto p-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
