import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import { ProtectedRoute } from "@/components/auth/ProtectedRoute";
import { AppShell } from "@/components/layout/AppShell";
import { ChatPage } from "@/pages/ChatPage";
import { ExplainPage } from "@/pages/ExplainPage";
import { ExplorerPage } from "@/pages/ExplorerPage";
import { LoginPage } from "@/pages/LoginPage";
import { RegisterPage } from "@/pages/RegisterPage";
import { RepositoriesPage } from "@/pages/RepositoriesPage";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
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
