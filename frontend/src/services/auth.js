import { apiGet, apiPost } from "@/services/api";

export function registerUser(payload) {
  return apiPost("/auth/register", payload);
}

export function loginUser(payload) {
  return apiPost("/auth/login", payload);
}

export function logoutUser() {
  return apiPost("/auth/logout");
}

export function fetchCurrentUser() {
  return apiGet("/auth/me");
}
