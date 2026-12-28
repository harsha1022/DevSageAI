import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AppRoutes } from "@/App";
import { StructuredSectionContent } from "@/lib/citations";
import { useAuthStore } from "@/store/useAuthStore";
import { useThemeStore } from "@/store/useThemeStore";

vi.mock("@monaco-editor/react", () => ({
  default: ({ value }) => <pre data-testid="monaco-editor-mock">{value}</pre>,
}));

vi.mock("mermaid", () => ({ default: { initialize: vi.fn(), render: vi.fn() } }));

function repo(id) {
  return {
    repo_id: id,
    full_name: `octocat/${id}`,
    selected_branch: "main",
    current_commit_sha: `sha-${id}`,
    indexing_status: "ready",
    languages: { python: 1 },
    file_count: 1,
    chunk_count: 1,
  };
}

function explanation(id) {
  return {
    commit_sha: `sha-${id}`,
    model: "m",
    sections: [
      {
        key: "overview",
        title: "Overview",
        content: `Explains ${id}`,
        citations: [],
        rejected_citations_count: 0,
      },
    ],
  };
}

const json = (body, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

function renderApp(path, routes) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input, init) => {
      const url = String(input);
      const match = routes.find(([pattern]) => pattern.test(url));
      if (match) return match[1](url, init);
      if (url.includes("/repositories?")) return json({ items: [repo("one"), repo("two")] });
      return json([]);
    }),
  );
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("StructuredSectionContent", () => {
  it("keeps numbering across blank lines and nests indented items", () => {
    const { container } = render(
      <StructuredSectionContent content={"1. First\n\n2. Second\n   - Detail\n\n3. Third"} />,
    );
    expect(container.querySelectorAll("ol")).toHaveLength(1);
    expect(container.querySelectorAll("ol > li")).toHaveLength(3);
    expect(container.querySelector("ol ul li")).toHaveTextContent("Detail");
  });

  it("continues numbering after a code block and shows code that is still streaming", () => {
    const { container } = render(
      <StructuredSectionContent content={"1. Run\n\n```sh\nnpm test\n```\n\n2. Then\n\n```js\nconst a = 1;"} />,
    );
    expect(container.querySelectorAll("ol")[1]).toHaveAttribute("start", "2");
    expect(screen.getByText("const a = 1;").tagName).toBe("PRE");
  });

  it("renders tables and links citations with framework paths", async () => {
    const onSelect = vi.fn();
    render(
      <StructuredSectionContent
        content={"| Route | File |\n| --- | --- |\n| `/x` | [app/[id]/page.tsx:2-4] |\n\n[unverified:a.py]"}
        citations={[{ file_path: "app/[id]/page.tsx", start_line: 2, end_line: 4 }]}
        onSelectCitation={onSelect}
      />,
    );
    expect(screen.getByRole("columnheader", { name: "Route" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Open app/[id]/page.tsx:2-4" }));
    expect(onSelect).toHaveBeenCalledWith({
      filePath: "app/[id]/page.tsx",
      startLine: 2,
      endLine: 4,
    });
    expect(screen.getByText("a.py (unverified)")).toBeInTheDocument();
  });
});

describe("Per-repository state", () => {
  beforeEach(() => {
    useAuthStore.getState().setAuth("token", { name: "Ada", email: "ada@example.com" });
  });

  it("does not show a generated explanation under another repository", async () => {
    const user = userEvent.setup();
    renderApp("/explain/one", [
      [/\/explanation$/, () => json({ error: { message: "none" } }, 404)],
      [/\/one\/explain$/, () => json(explanation("one"))],
    ]);
    await user.click(await screen.findByRole("button", { name: /generate explanation/i }));
    expect(await screen.findByText("Explains one")).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText("Repository to explain"), "two");
    expect(await screen.findByText("No explanation yet")).toBeInTheDocument();
    expect(screen.queryByText("Explains one")).not.toBeInTheDocument();
  });

  it("keeps the current diagram drawing when an earlier draw finishes late", async () => {
    const { default: mermaid } = await import("mermaid");
    const draws = [];
    mermaid.render.mockImplementation(
      () =>
        new Promise((resolve) => {
          const element = document.createElement("div");
          element.id = `dmermaid_draw_${draws.length}`;
          document.body.append(element);
          draws.push(() => resolve({ svg: "<svg></svg>" }));
        }),
    );
    const withDiagram = explanation("one");
    withDiagram.sections[0].mermaid_diagram = "flowchart TD\n  A --> B";
    renderApp("/explain/one", [[/\/explanation$/, () => json(withDiagram)]]);
    await waitFor(() => expect(draws).toHaveLength(1));

    const { theme, toggleTheme } = useThemeStore.getState();
    act(() => toggleTheme());
    expect(useThemeStore.getState().theme).not.toBe(theme);
    await waitFor(() => expect(draws).toHaveLength(2));
    await act(async () => draws[0]());
    expect(document.getElementById("dmermaid_draw_1")).toBeInTheDocument();

    await act(async () => draws[1]());
    expect(document.getElementById("dmermaid_draw_1")).not.toBeInTheDocument();
  });

  it("returns the question to the input when the answer fails", async () => {
    const user = userEvent.setup();
    renderApp("/chat/one", [
      [
        /\/chat$/,
        () =>
          new Response('event: error\ndata: {"message":"OpenAI API rate limit reached"}\n\n', {
            status: 200,
          }),
      ],
    ]);
    const input = await screen.findByLabelText(/ask a question/i);
    await user.type(input, "Where is main?");
    await user.click(screen.getByRole("button", { name: /send question/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent("rate limit");
    await waitFor(() => expect(input).toHaveValue("Where is main?"));
  });
});
