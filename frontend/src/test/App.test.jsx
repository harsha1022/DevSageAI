import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AppRoutes } from "@/App";
import { useAuthStore } from "@/store/useAuthStore";
import { useThemeStore } from "@/store/useThemeStore";

vi.mock("@monaco-editor/react", () => ({
  default: ({ value }) => <pre data-testid="monaco-editor-mock">{value}</pre>,
}));

vi.mock("mermaid", () => ({
  default: {
    initialize: vi.fn(),
    render: vi.fn().mockResolvedValue({
      svg: '<svg data-testid="mermaid-svg"><text>Client -&gt; API</text></svg>',
    }),
  },
}));

const SAMPLE_USER = {
  user_id: "user-1",
  name: "Ada Lovelace",
  email: "ada@example.com",
  role: "developer",
  created_at: "2026-12-11T13:00:00Z",
};

const SAMPLE_REPO = {
  repo_id: "repo-1",
  owner_id: "user-1",
  repo_name: "sample-repo",
  full_name: "octocat/sample-repo",
  description: "Sample repo",
  provider: "github_public",
  default_branch: "main",
  selected_branch: "main",
  current_commit_sha: "abc123456",
  indexing_status: "ready",
  languages: { python: 2 },
  file_count: 2,
  chunk_count: 5,
  last_indexed_at: "2026-12-11T13:00:00Z",
  created_at: "2026-12-11T13:00:00Z",
};

function renderApp(initialPath = "/") {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
    },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialPath]}>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Repo Explainer Application", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    useAuthStore.getState().clearAuth();
    useThemeStore.getState().setTheme("dark");
  });

  it("redirects unauthenticated users to login and validates empty form submission", async () => {
    const user = userEvent.setup();
    renderApp("/repositories");

    expect(screen.getByText("Sign in to Repo Explainer")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /sign in/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(/valid email/i);
  });

  it("logs in, renders Repositories workspace, and toggles light/dark theme", async () => {
    const fetchMock = vi.fn().mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/login")) {
        return {
          ok: true,
          json: async () => ({
            access_token: "jwt-token-123",
            token_type: "bearer",
            expires_in: 3600,
            user: SAMPLE_USER,
          }),
        };
      }
      if (url.includes("/repositories")) {
        return {
          ok: true,
          json: async () => ({ items: [], total: 0, page: 1, page_size: 50 }),
        };
      }
      return { ok: false, status: 404, json: async () => ({}) };
    });
    vi.stubGlobal("fetch", fetchMock);

    const user = userEvent.setup();
    renderApp("/login");

    await user.type(screen.getByLabelText(/email/i), "ada@example.com");
    await user.type(screen.getByLabelText(/password/i), "StrongPassword123!");
    await user.click(screen.getByRole("button", { name: /sign in/i }));

    expect(
      await screen.findByText("Connect Public GitHub Repository", {}, { timeout: 4000 }),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /switch to light theme/i }));
    expect(document.documentElement.classList.contains("dark")).toBe(false);
  });

  it("connects a repository and shows Explain, Explorer, and Chat actions", async () => {
    useAuthStore.getState().setAuth("jwt-token-123", SAMPLE_USER);
    let connected = false;

    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (input, init) => {
        const url = String(input);
        if (url.endsWith("/repositories/connect") && init?.method === "POST") {
          connected = true;
          return { ok: true, json: async () => SAMPLE_REPO };
        }
        if (url.includes("/repositories/repo-1/status")) {
          return {
            ok: true,
            json: async () => ({
              repo_id: "repo-1",
              indexing_status: "ready",
              current_commit_sha: "abc123456",
              selected_branch: "main",
              last_indexed_at: "2026-12-11T13:00:00Z",
              latest_job: null,
            }),
          };
        }
        if (url.includes("/repositories/repo-1/branches")) {
          return { ok: true, json: async () => [{ name: "main", protected: false }] };
        }
        if (url.includes("/repositories")) {
          return {
            ok: true,
            json: async () => ({
              items: connected ? [SAMPLE_REPO] : [],
              total: connected ? 1 : 0,
              page: 1,
              page_size: 50,
            }),
          };
        }
        return { ok: false, status: 404, json: async () => ({}) };
      }),
    );

    const user = userEvent.setup();
    renderApp("/repositories");

    await waitFor(() => {
      expect(screen.getByText(/no repositories connected yet/i)).toBeInTheDocument();
    });

    await user.type(
      screen.getByLabelText(/github repository url/i),
      "https://github.com/octocat/sample-repo",
    );
    await user.click(screen.getByRole("button", { name: /^connect$/i }));

    await waitFor(() => {
      expect(screen.getByText("octocat/sample-repo")).toBeInTheDocument();
      expect(screen.getByRole("link", { name: /explain$/i })).toHaveAttribute(
        "href",
        "/explain/repo-1",
      );
    });
  });

  it("renders Explorer with indexed files, Monaco source, and AST chunks", async () => {
    useAuthStore.getState().setAuth("jwt-token-123", SAMPLE_USER);

    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (input) => {
        const url = String(input);
        if (url.includes("/files/content")) {
          return {
            ok: true,
            json: async () => ({
              repo_id: "repo-1",
              commit_sha: "abc123456",
              file_path: "python_app/auth.py",
              language: "python",
              line_count: 10,
              content: "class AuthManager:\n    pass\n",
              imports: ["import hashlib"],
              symbols: [
                {
                  name: "AuthManager",
                  symbol_type: "class",
                  parent_symbol: null,
                  start_line: 1,
                  end_line: 2,
                },
              ],
              chunks: [
                {
                  chunk_id: "chunk-1",
                  repo_id: "repo-1",
                  commit_sha: "abc123456",
                  file_path: "python_app/auth.py",
                  language: "python",
                  symbol_name: "AuthManager",
                  symbol_type: "class",
                  parent_symbol: null,
                  start_line: 1,
                  end_line: 2,
                  content: "class AuthManager:\n    pass",
                  imports: ["import hashlib"],
                  content_hash: "1234567890abcdef",
                  is_test: false,
                },
              ],
            }),
          };
        }
        if (url.includes("/files")) {
          return {
            ok: true,
            json: async () => [
              {
                file_path: "python_app/auth.py",
                language: "python",
                line_count: 10,
                content_hash: "abcdef",
                imports: ["import hashlib"],
                symbols: [],
                file_kind: "source",
                is_test: false,
                last_indexed: "2026-12-11T13:00:00Z",
              },
            ],
          };
        }
        if (url.includes("/repositories")) {
          return {
            ok: true,
            json: async () => ({ items: [SAMPLE_REPO], total: 1, page: 1, page_size: 50 }),
          };
        }
        return { ok: false, status: 404, json: async () => ({}) };
      }),
    );

    renderApp("/explorer/repo-1");

    await waitFor(() => {
      expect(screen.getByTestId("monaco-editor-mock")).toHaveTextContent("class AuthManager:");
      expect(screen.getByText("AuthManager")).toBeInTheDocument();
    });
  });

  it("generates 6-section explanation with Mermaid diagram and clickable citations", async () => {
    useAuthStore.getState().setAuth("jwt-token-123", SAMPLE_USER);

    const explanationPayload = {
      explanation_id: "exp-1",
      repo_id: "repo-1",
      repo_full_name: "octocat/sample-repo",
      commit_sha: "abc123456",
      model: "gpt-4o-mini",
      provider: "openai",
      created_at: "2026-12-11T13:00:00Z",
      sections: [
        {
          key: "overview",
          title: "Overview",
          content: "### Purpose & Problem Solved\n- Auth helper repo [README.md:1-3].",
          mermaid_diagram: null,
          citations: [
            {
              file_path: "README.md",
              start_line: 1,
              end_line: 3,
              symbol_name: null,
              snippet: "# Sample Repo",
              verified: true,
            },
          ],
          rejected_citations_count: 0,
        },
        {
          key: "tech_stack",
          title: "Tech Stack",
          content: "Uses FastAPI [requirements.txt:1-1].",
          mermaid_diagram: null,
          citations: [],
          rejected_citations_count: 0,
        },
        {
          key: "architecture",
          title: "Architecture",
          content: "Layered API [python_app/auth.py:1-5].",
          mermaid_diagram: "flowchart TD\n  Client --> API",
          citations: [],
          rejected_citations_count: 0,
        },
        {
          key: "workflows",
          title: "Workflows",
          content: "Sign and verify tokens [python_app/auth.py:1-5].",
          mermaid_diagram: null,
          citations: [],
          rejected_citations_count: 0,
        },
        {
          key: "apis",
          title: "APIs",
          content: "not found",
          mermaid_diagram: null,
          citations: [],
          rejected_citations_count: 0,
        },
        {
          key: "main_functions",
          title: "Main Functions",
          content: "AuthManager verifies tokens [python_app/auth.py:1-5].",
          mermaid_diagram: null,
          citations: [],
          rejected_citations_count: 0,
        },
      ],
    };

    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (input, init) => {
        const url = String(input);
        if (url.endsWith("/explanation")) {
          return {
            ok: false,
            status: 404,
            json: async () => ({ detail: "No explanation yet" }),
          };
        }
        if (url.endsWith("/explain") && init?.method === "POST") {
          return { ok: true, json: async () => explanationPayload };
        }
        if (url.includes("/files/content")) {
          return {
            ok: true,
            json: async () => ({
              repo_id: "repo-1",
              commit_sha: "abc123456",
              file_path: "README.md",
              language: "markdown",
              line_count: 3,
              content: "# Sample Repo\nExplains auth.",
              imports: [],
              symbols: [],
              chunks: [],
            }),
          };
        }
        if (url.includes("/repositories")) {
          return {
            ok: true,
            json: async () => ({ items: [SAMPLE_REPO], total: 1, page: 1, page_size: 50 }),
          };
        }
        return { ok: false, status: 404, json: async () => ({}) };
      }),
    );

    const user = userEvent.setup();
    renderApp("/explain/repo-1");

    const generateBtn = await screen.findByRole("button", { name: /generate explanation/i });
    await user.click(generateBtn);

    expect(await screen.findByText("Overview")).toBeInTheDocument();
    expect(screen.getByText("Purpose & Problem Solved")).toBeInTheDocument();
    expect(screen.getByText("Tech Stack")).toBeInTheDocument();
    expect(screen.getByText("Architecture")).toBeInTheDocument();
    expect(screen.getByText("Workflows")).toBeInTheDocument();
    expect(screen.getByText("APIs")).toBeInTheDocument();
    expect(screen.getByText("Main Functions")).toBeInTheDocument();
    expect(await screen.findByTestId("mermaid-svg")).toBeInTheDocument();

    const citeButtons = screen.getAllByRole("button", { name: /README\.md:1-3/i });
    await user.click(citeButtons[0]);
    await waitFor(() => {
      expect(screen.getByTestId("monaco-editor-mock")).toHaveTextContent("# Sample Repo");
    });

    expect(screen.getByRole("link", { name: /ask follow-up questions/i })).toHaveAttribute(
      "href",
      "/chat/repo-1",
    );
  });

  it("sanitizes Mermaid edge labels and cleans up stray Mermaid DOM errors", async () => {
    useAuthStore.getState().setAuth("jwt-token-123", SAMPLE_USER);
    const mermaidMod = (await import("mermaid")).default;
    mermaidMod.render.mockImplementationOnce(async (_id, chart) => {
      const stray = document.createElement("div");
      stray.id = "dmermaid_test_stray";
      stray.textContent = "Syntax error in text";
      document.body.appendChild(stray);
      expect(chart).toContain('-->|"Calls make_prediction()"|');
      return { svg: '<svg data-testid="mermaid-svg"><text>Sanitized</text></svg>' };
    });

    const cachedExplanation = {
      explanation_id: "exp-mermaid",
      repo_id: "repo-1",
      repo_full_name: "octocat/sample-repo",
      commit_sha: "abc123456",
      model: "gemini-3.5-flash-lite",
      provider: "gemini",
      created_at: "2026-12-11T13:00:00Z",
      sections: [
        {
          key: "architecture",
          title: "Architecture",
          content: "Layered flow [python_app/auth.py:1-5].",
          mermaid_diagram: 'flowchart TD\n  App["UI"] -->|Calls make_prediction()| Predict["Predict"]',
          citations: [],
          rejected_citations_count: 0,
        },
      ],
    };

    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (input) => {
        const url = String(input);
        if (url.endsWith("/explanation")) {
          return { ok: true, json: async () => cachedExplanation };
        }
        if (url.includes("/repositories")) {
          return {
            ok: true,
            json: async () => ({ items: [SAMPLE_REPO], total: 1, page: 1, page_size: 50 }),
          };
        }
        return { ok: false, status: 404, json: async () => ({}) };
      }),
    );

    renderApp("/explain/repo-1");

    expect(await screen.findByTestId("mermaid-svg")).toBeInTheDocument();
    expect(mermaidMod.initialize).toHaveBeenCalledWith(
      expect.objectContaining({ suppressErrorRendering: true }),
    );
    expect(document.getElementById("dmermaid_test_stray")).toBeNull();
  });

  it("streams follow-up RAG chat response and opens Monaco viewer on citation click", async () => {
    useAuthStore.getState().setAuth("jwt-token-123", SAMPLE_USER);

    const ssePayload = [
      'event: status\ndata: {"stage":"retrieving"}\n\n',
      'event: retrieval\ndata: {"conversation_id":"conv-1","commit_sha":"abc123456","chunks":[{"chunk_id":"c1","file_path":"python_app/auth.py","language":"python","symbol_name":"sign_token","symbol_type":"method","parent_symbol":"AuthManager","start_line":13,"end_line":19,"content":"def sign_token(self): pass","imports":["import hashlib"],"is_test":false,"score":0.032,"source":"hybrid","relation":null}]}\n\n',
      'event: token\ndata: {"delta":"Token signing uses HMAC in "}\n\n',
      'event: token\ndata: {"delta":"[python_app/auth.py:13-19]."}\n\n',
      'event: citations\ndata: {"citations":[{"file_path":"python_app/auth.py","start_line":13,"end_line":19,"symbol_name":"AuthManager.sign_token","snippet":"def sign_token","verified":true}],"insufficient_evidence":false,"rejected_count":0,"answer":"Token signing uses HMAC in [python_app/auth.py:13-19]."}\n\n',
      'event: done\ndata: {"conversation_id":"conv-1","message_id":"msg-2","commit_sha":"abc123456","model":"gpt-4o-mini","provider":"openai"}\n\n',
    ].join("");

    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (input, init) => {
        const url = String(input);
        if (url.endsWith("/chat") && init?.method === "POST") {
          const encoder = new TextEncoder();
          const stream = new ReadableStream({
            start(controller) {
              controller.enqueue(encoder.encode(ssePayload));
              controller.close();
            },
          });
          return new Response(stream, {
            status: 200,
            headers: { "Content-Type": "text/event-stream" },
          });
        }
        if (url.includes("/conversations/conv-1")) {
          return {
            ok: true,
            json: async () => ({
              conversation_id: "conv-1",
              user_id: "user-1",
              repo_id: "repo-1",
              commit_sha: "abc123456",
              title: "How are tokens signed?",
              messages: [
                {
                  message_id: "msg-1",
                  role: "user",
                  content: "How are tokens signed?",
                  citations: [],
                  retrieved_chunks: [],
                  insufficient_evidence: false,
                  created_at: "2026-12-11T13:00:00Z",
                },
                {
                  message_id: "msg-2",
                  role: "assistant",
                  content: "Token signing uses HMAC in [python_app/auth.py:13-19].",
                  citations: [
                    {
                      file_path: "python_app/auth.py",
                      start_line: 13,
                      end_line: 19,
                      symbol_name: "AuthManager.sign_token",
                      snippet: "def sign_token",
                      verified: true,
                    },
                  ],
                  retrieved_chunks: [],
                  insufficient_evidence: false,
                  created_at: "2026-12-11T13:00:01Z",
                },
              ],
              created_at: "2026-12-11T13:00:00Z",
              updated_at: "2026-12-11T13:00:01Z",
            }),
          };
        }
        if (url.includes("/conversations")) {
          return { ok: true, json: async () => [] };
        }
        if (url.includes("/files/content")) {
          return {
            ok: true,
            json: async () => ({
              repo_id: "repo-1",
              commit_sha: "abc123456",
              file_path: "python_app/auth.py",
              language: "python",
              line_count: 25,
              content: "class AuthManager:\n    def sign_token(self):\n        pass\n",
              imports: [],
              symbols: [],
              chunks: [],
            }),
          };
        }
        if (url.includes("/files")) {
          return {
            ok: true,
            json: async () => [
              {
                file_path: "python_app/auth.py",
                language: "python",
                line_count: 25,
                content_hash: "h1",
                imports: [],
                symbols: [
                  {
                    name: "sign_token",
                    symbol_type: "method",
                    parent_symbol: "AuthManager",
                    start_line: 13,
                    end_line: 19,
                  },
                ],
                file_kind: "source",
                is_test: false,
                last_indexed: "2026-12-11T13:00:00Z",
              },
            ],
          };
        }
        if (url.includes("/repositories")) {
          return {
            ok: true,
            json: async () => ({ items: [SAMPLE_REPO], total: 1, page: 1, page_size: 50 }),
          };
        }
        return { ok: false, status: 404, json: async () => ({}) };
      }),
    );

    const user = userEvent.setup();
    renderApp("/chat/repo-1");

    const langSelect = await screen.findByLabelText(/^language$/i);
    await waitFor(() => {
      const options = Array.from(langSelect.querySelectorAll("option")).map((o) => o.textContent);
      expect(options).toEqual(["All languages", "Python"]);
    });

    const input = await screen.findByLabelText(/ask a question about the repository/i);
    await user.type(input, "How are tokens signed?");
    await user.click(screen.getByRole("button", { name: /send question/i }));

    expect(await screen.findByText(/Token signing uses HMAC in/i)).toBeInTheDocument();
    const citationButtons = await screen.findAllByRole("button", {
      name: /python_app\/auth\.py:13-19/i,
    });
    expect(citationButtons.length).toBeGreaterThanOrEqual(1);

    await user.click(citationButtons[0]);
    await waitFor(() => {
      expect(screen.getByTestId("monaco-editor-mock")).toHaveTextContent("def sign_token(self):");
    });
  });

  it("scopes symbol type options to the selected language and clears incompatible symbols", async () => {
    useAuthStore.getState().setAuth("jwt-token-123", SAMPLE_USER);
    const jsJsonRepo = {
      ...SAMPLE_REPO,
      languages: { javascript: 2, json: 1 },
      file_count: 3,
      chunk_count: 5,
    };

    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (input) => {
        const url = String(input);
        if (url.includes("/conversations")) {
          return { ok: true, json: async () => [] };
        }
        if (url.includes("/files")) {
          return {
            ok: true,
            json: async () => [
              {
                file_path: "src/App.jsx",
                language: "javascript",
                line_count: 20,
                content_hash: "h1",
                imports: [],
                symbols: [
                  {
                    name: "App",
                    symbol_type: "function",
                    parent_symbol: null,
                    start_line: 1,
                    end_line: 20,
                  },
                ],
                file_kind: "source",
                is_test: false,
                last_indexed: "2026-12-11T13:00:00Z",
              },
              {
                file_path: "db.json",
                language: "json",
                line_count: 10,
                content_hash: "h2",
                imports: [],
                symbols: [],
                file_kind: "manifest",
                is_test: false,
                last_indexed: "2026-12-11T13:00:00Z",
              },
            ],
          };
        }
        if (url.includes("/repositories")) {
          return {
            ok: true,
            json: async () => ({ items: [jsJsonRepo], total: 1, page: 1, page_size: 50 }),
          };
        }
        return { ok: false, status: 404, json: async () => ({}) };
      }),
    );

    const user = userEvent.setup();
    renderApp("/chat/repo-1");

    const langSelect = await screen.findByLabelText(/^language$/i);
    const symSelect = await screen.findByLabelText(/^symbol type$/i);

    await waitFor(() => {
      const symOptions = Array.from(symSelect.querySelectorAll("option")).map((o) => o.textContent);
      expect(symOptions).toEqual(["All symbols", "Function"]);
    });

    await user.selectOptions(symSelect, "function");
    expect(symSelect).toHaveValue("function");

    await user.selectOptions(langSelect, "json");
    await waitFor(() => {
      const symOptions = Array.from(symSelect.querySelectorAll("option")).map((o) => o.textContent);
      expect(symOptions).toEqual(["All symbols"]);
      expect(symSelect).toHaveValue("");
    });
  });
});
