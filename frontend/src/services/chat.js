import { apiDelete, apiGet, ApiError } from "@/services/api";
import { useAuthStore } from "@/store/useAuthStore";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "/api/v1";

export function listConversations(repoId) {
  const params = repoId ? `?repo_id=${encodeURIComponent(repoId)}` : "";
  return apiGet(`/conversations${params}`);
}

export function getConversation(conversationId) {
  return apiGet(`/conversations/${encodeURIComponent(conversationId)}`);
}

export function deleteConversation(conversationId) {
  return apiDelete(`/conversations/${encodeURIComponent(conversationId)}`);
}

export async function streamChat(payload, handlers, signal) {
  const token = useAuthStore.getState().token;
  const headers = {
    "Content-Type": "application/json",
    Accept: "text/event-stream",
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  const response = await fetch(`${API_BASE_URL}/chat`, {
    method: "POST",
    headers,
    body: JSON.stringify({ ...payload, stream: true }),
    signal,
  });

  if (!response.ok) {
    if (response.status === 401 && token) {
      useAuthStore.getState().clearAuth();
    }
    let message = `Chat request failed with status ${response.status}`;
    try {
      const errBody = await response.json();
      message = errBody.error?.message || errBody.detail || message;
    } catch {
      // ignore non-JSON error payload
    }
    throw new ApiError(message, response.status);
  }

  const reader = response.body?.getReader();
  if (!reader) {
    throw new ApiError("Streaming response body is unavailable", 500);
  }

  const decoder = new TextDecoder();
  let buffer = "";

  const processBlock = (rawBlock) => {
    const lines = rawBlock.split(/\r?\n/);
    let eventName = "message";
    const dataLines = [];

    for (const line of lines) {
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trim());
      }
    }

    if (dataLines.length === 0) return;
    const data = JSON.parse(dataLines.join("\n"));

    if (eventName === "status" && typeof data.stage === "string") {
      handlers.onStatus?.(data.stage);
    } else if (eventName === "retrieval") {
      handlers.onRetrieval?.(data);
    } else if (eventName === "token" && typeof data.delta === "string") {
      handlers.onToken?.(data.delta);
    } else if (eventName === "citations") {
      handlers.onCitations?.(data);
    } else if (eventName === "done") {
      handlers.onDone?.(data);
    } else if (eventName === "error") {
      const msg = typeof data.message === "string" ? data.message : "Streaming error";
      handlers.onError?.(msg);
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const block = buffer.slice(0, boundary).trim();
      buffer = buffer.slice(boundary + 2);
      if (block) {
        processBlock(block);
      }
      boundary = buffer.indexOf("\n\n");
    }
  }

  const trailing = buffer.trim();
  if (trailing) {
    processBlock(trailing);
  }
}
