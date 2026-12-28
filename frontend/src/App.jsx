import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { lazy } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import { ProtectedRoute } from "@/components/auth/ProtectedRoute";
import { AppShell } from "@/components/layout/AppShell";
import { LoginPage } from "@/pages/LoginPage";
import { RegisterPage } from "@/pages/RegisterPage";
import { RepositoriesPage } from "@/pages/RepositoriesPage";

// Loaded on first visit, so signing in does not download the code viewer
const ChatPage = lazy(() => import("@/pages/ChatPage").then((m) => ({ default: m.ChatPage })));
const ExplainPage = lazy(() =>
  import("@/pages/ExplainPage").then((m) => ({ default: m.ExplainPage })),
);
const ExplorerPage = lazy(() =>
  import("@/pages/ExplorerPage").then((m) => ({ default: m.ExplorerPage })),
);

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      // Repeating a 4xx request cannot succeed and only delays the error message
      retry: (failureCount, error) =>
        !(error?.status >= 400 && error?.status < 500) && failureCount < 2,
    },
  },
});

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<RegisterPage />} />

      <Route element={<ProtectedRoute />}>
        <Route element={<AppShell />}>
          <Route path="/" element={<RepositoriesPage />} />
          <Route path="/repositories" element={<RepositoriesPage />} />
          <Route path="/explain" element={<ExplainPage />} />
          <Route path="/explain/:repoId" element={<ExplainPage />} />
          <Route path="/explorer" element={<ExplorerPage />} />
          <Route path="/explorer/:repoId" element={<ExplorerPage />} />
          <Route path="/chat" element={<ChatPage />} />
          <Route path="/chat/:repoId" element={<ChatPage />} />
        </Route>
      </Route>

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </QueryClientProvider>
  );
}

export default App;
