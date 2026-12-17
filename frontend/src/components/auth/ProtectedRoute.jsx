import { Navigate, Outlet, useLocation } from "react-router-dom";

import { useAuthStore } from "@/store/useAuthStore";

export function ProtectedRoute() {
  const token = useAuthStore((state) => state.token);
  const location = useLocation();

  if (!token) {
    return <Navigate to="/login" state={{ from: location.pathname }} replace />;
  }

  return <Outlet />;
}
