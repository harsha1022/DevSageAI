import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, MessageSquarePlus, Send, Square, Trash2 } from "lucide-react";
import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import { RepoPicker } from "@/components/repo/RepoPicker";
import { SourceViewer } from "@/components/repo/SourceViewer";
import { Button } from "@/components/ui/button";
import { ErrorNotice, NoRepositories, NotIndexedNotice } from "@/components/ui/notice";
import { useActiveRepo } from "@/hooks/useActiveRepo";
import { CitationList, StructuredSectionContent } from "@/lib/citations";
import {
  formatLanguageLabel,
  formatSymbolLabel,
  getRepoUsedLanguages,
  getRepoUsedSymbolTypes,
  symbolPath,
} from "@/lib/format";
import { cn } from "@/lib/utils";
import { deleteConversation, getConversation, listConversations, streamChat } from "@/services/chat";
import { listIndexedFiles } from "@/services/repositories";

const STAGE_LABELS = {
  retrieving: "Searching the code...",
  generating: "Writing the answer...",
  validating: "Checking citations...",
};

const RELATION_LABELS = {
  parent_class: "parent class",
  related_test: "related test",
  caller_or_reference: "uses this code",
};

export function ChatPage() {
  const navigate = useNavigate();
  const { repos, activeRepo, activeRepoId, isLoading, error } = useActiveRepo();

  if (isLoading) {
    return <p className="p-6 text-sm text-muted-foreground">Loading repositories...</p>;
  }
  if (error) return <ErrorNotice className="m-6">{error.message}</ErrorNotice>;
  if (repos.length === 0) {
    return (
      <NoRepositories>
        Connect and index a public GitHub repository, then ask questions about its code here.
      </NoRepositories>
    );
  }
  return (
    <RepoChat
      // Messages, filters and a running answer belong to one repository
      key={activeRepoId}
      repo={activeRepo}
      repoId={activeRepoId}
      picker={
        <RepoPicker
          label="Chat repository"
          repos={repos}
          activeRepo={activeRepo}
          activeRepoId={activeRepoId}
          onChange={(id) => navigate(`/chat/${id}`)}
        />
      }
    />
  );
}

const Message = memo(function Message({ message, onSelectCitation }) {
  if (message.role === "user") {
    return (
      <div className="ml-auto w-fit max-w-[85%] whitespace-pre-wrap break-words rounded-lg bg-secondary px-3.5 py-2 text-[15px] leading-relaxed">
        {message.content}
      </div>
    );
  }
  return (
    <div className="space-y-3">
      <StructuredSectionContent
        content={message.content}
        citations={message.citations}
        onSelectCitation={onSelectCitation}
      />
      {message.stopped && (
        <p className="text-[13px] text-muted-foreground">Stopped. This answer is not saved.</p>
      )}
      {message.insufficient_evidence && (
        <p className="flex items-start gap-1.5 text-[13px] text-warning">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
          The code that was found may not fully answer this question.
        </p>
      )}
      <CitationList citations={message.citations} onSelectCitation={onSelectCitation} />
    </div>
  );
});

function localMessage(role, content, extra = {}) {
  return {
    message_id: `local-${role}-${Date.now()}`,
    role,
    content,
    citations: [],
    retrieved_chunks: [],
    insufficient_evidence: false,
    ...extra,
  };
}

function RepoChat({ repo, repoId, picker }) {
  const queryClient = useQueryClient();
  const commitSha = repo?.current_commit_sha;
  const abortRef = useRef(null);
  const openRequestRef = useRef(null);
  const scrollRef = useRef(null);
  const followRef = useRef(true);

  const [conversationId, setConversationId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [contextChunks, setContextChunks] = useState([]);
  const [question, setQuestion] = useState("");
  const [filters, setFilters] = useState({ language: "", symbol_type: "", include_tests: true });
  const [stage, setStage] = useState(null);
  const [streamingContent, setStreamingContent] = useState("");
  const [chatError, setChatError] = useState(null);
  const [rightTab, setRightTab] = useState("evidence");
  const [selectedSource, setSelectedSource] = useState(null);
  const isStreaming = stage !== null;

  const filesQuery = useQuery({
    queryKey: ["repo-files-all", repoId, commitSha],
    queryFn: () => listIndexedFiles(repoId),
    enabled: Boolean(commitSha),
  });
  const usedLanguages = useMemo(
    () => getRepoUsedLanguages(repo, filesQuery.data),
    [repo, filesQuery.data],
  );
  const usedSymbolTypes = useMemo(
    () => getRepoUsedSymbolTypes(filesQuery.data, filters.language),
    [filesQuery.data, filters.language],
  );

  const conversationsQuery = useQuery({
    queryKey: ["conversations", repoId],
    queryFn: () => listConversations(repoId),
    enabled: Boolean(repoId),
  });

  useEffect(() => () => abortRef.current?.abort(), []);

  // Follow new text, unless the reader has scrolled up
  useEffect(() => {
    const el = scrollRef.current;
    if (el && followRef.current) el.scrollTop = el.scrollHeight;
  }, [messages, streamingContent]);

  function resetConversation() {
    abortRef.current?.abort();
    openRequestRef.current = null;
    followRef.current = true;
    setConversationId(null);
    setMessages([]);
    setContextChunks([]);
    setChatError(null);
  }

  async function openConversation(id) {
    resetConversation();
    openRequestRef.current = id;
    setConversationId(id);
    try {
      const detail = await getConversation(id);
      if (openRequestRef.current !== id) return;
      setMessages(detail.messages);
      setContextChunks(
        detail.messages.findLast((m) => m.retrieved_chunks.length > 0)?.retrieved_chunks ?? [],
      );
    } catch (err) {
      if (openRequestRef.current === id) setChatError(err.message);
    }
  }

  const deleteMutation = useMutation({
    mutationFn: deleteConversation,
    onSuccess: (_data, deletedId) => {
      if (conversationId === deletedId) resetConversation();
      void queryClient.invalidateQueries({ queryKey: ["conversations", repoId] });
    },
    onError: (err) => setChatError(err.message),
  });

  const openCitation = useCallback((target) => {
    setSelectedSource(target);
    setRightTab("source");
  }, []);

  function selectLanguage(language) {
    const available = getRepoUsedSymbolTypes(filesQuery.data, language);
    setFilters((prev) => ({
      ...prev,
      language,
      symbol_type: available.includes(prev.symbol_type) ? prev.symbol_type : "",
    }));
  }

  async function submitQuestion() {
    const trimmed = question.trim();
    if (!trimmed || !commitSha || isStreaming) return;

    const userMessage = localMessage("user", trimmed);
    followRef.current = true;
    setChatError(null);
    setStage("retrieving");
    setStreamingContent("");
    setMessages((prev) => [...prev, userMessage]);
    setQuestion("");

    const controller = new AbortController();
    abortRef.current = controller;
    const isCurrent = () => abortRef.current === controller && !controller.signal.aborted;

    let answer = "";
    let chunks = [];
    let citations = [];
    let insufficient = false;
    let finished = false;
    let failure = null;

    try {
      await streamChat(
        {
          repo_id: repoId,
          message: trimmed,
          conversation_id: conversationId,
          filters: {
            language: filters.language || null,
            symbol_type: filters.symbol_type || null,
            include_tests: filters.include_tests,
          },
        },
        {
          onStatus: (next) => isCurrent() && setStage(next),
          onRetrieval: (payload) => {
            chunks = payload.chunks;
            if (isCurrent()) setContextChunks(chunks);
          },
          onToken: (delta) => {
            answer += delta;
            if (isCurrent()) setStreamingContent(answer);
          },
          onCitations: (payload) => {
            citations = payload.citations;
            insufficient = payload.insufficient_evidence;
            answer = payload.answer;
          },
          onDone: (payload) => {
            finished = true;
            void queryClient.invalidateQueries({ queryKey: ["conversations", repoId] });
            if (!isCurrent()) return;
            setConversationId(payload.conversation_id);
            setMessages((prev) => [
              ...prev,
              localMessage("assistant", answer, {
                message_id: payload.message_id,
                citations,
                retrieved_chunks: chunks,
                insufficient_evidence: insufficient,
              }),
            ]);
          },
          onError: (msg) => {
            failure = msg;
          },
        },
        controller.signal,
      );
      if (!finished && !failure) failure = "The connection closed before the answer was complete.";
    } catch (err) {
      failure = err instanceof Error ? err.message : "The answer could not be loaded.";
    }

    // Another conversation is open by now, and it owns the state
    if (abortRef.current !== controller) return;
    abortRef.current = null;
    setStage(null);
    setStreamingContent("");

    const stoppedByReader = controller.signal.reason === "stopped";
    if (controller.signal.aborted && !stoppedByReader) return;
    if (finished) return;
    if (stoppedByReader && answer) {
      setMessages((prev) => [...prev, localMessage("assistant", answer, { stopped: true })]);
      return;
    }
    // Nothing was answered: hand the question back so it can be sent again
    setMessages((prev) => prev.filter((m) => m !== userMessage));
    setQuestion((current) => current || trimmed);
    if (!stoppedByReader) setChatError(failure);
  }

  function handleKeyDown(event) {
    // `isComposing`: Enter confirms a word when typing with an input method editor
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void submitQuestion();
    }
  }

  const symbolOptions = filesQuery.data ? usedSymbolTypes : ["function", "method", "class"];

  return (
    <div className="flex flex-col lg:h-full">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b px-4 py-3">
        {picker}
        <Button size="sm" variant="outline" onClick={resetConversation}>
          <MessageSquarePlus className="h-4 w-4" />
          New Chat
        </Button>
      </div>

      {!commitSha && (
        <div className="px-4 pt-3">
          <NotIndexedNotice>Index this repository first, then ask about its code.</NotIndexedNotice>
        </div>
      )}

      <div className="grid min-h-0 flex-1 lg:grid-cols-[220px_minmax(0,1.25fr)_minmax(0,1fr)]">
        <section
          aria-label="Filters and history"
          className="order-3 space-y-5 overflow-y-auto border-t p-3 lg:order-1 lg:border-r lg:border-t-0"
        >
          <div>
            <h2 className="mb-1.5 text-sm font-semibold">Conversations</h2>
            {conversationsQuery.isLoading ? (
              <p className="text-[13px] text-muted-foreground">Loading history...</p>
            ) : conversationsQuery.isError ? (
              <p className="text-[13px] text-destructive">{conversationsQuery.error.message}</p>
            ) : conversationsQuery.data?.length > 0 ? (
              conversationsQuery.data.map((conv) => (
                <div
                  key={conv.conversation_id}
                  className={cn(
                    "-mx-1 flex items-center rounded",
                    conversationId === conv.conversation_id
                      ? "bg-primary/10 text-primary"
                      : "hover:bg-accent",
                  )}
                >
                  <button
                    type="button"
                    title={conv.title}
                    onClick={() => void openConversation(conv.conversation_id)}
                    className="min-w-0 flex-1 truncate rounded px-2 py-1.5 text-left text-sm"
                  >
                    {conv.title}
                  </button>
                  <button
                    type="button"
                    aria-label={`Delete conversation ${conv.title}`}
                    title="Delete conversation"
                    disabled={deleteMutation.isPending}
                    onClick={() => deleteMutation.mutate(conv.conversation_id)}
                    className="shrink-0 rounded p-2 text-muted-foreground hover:text-destructive"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))
            ) : (
              <p className="text-[13px] text-muted-foreground">No conversations yet.</p>
            )}
          </div>

          <fieldset className="space-y-2.5">
            <legend className="mb-1.5 text-sm font-semibold">Search in</legend>
            <div className="space-y-1">
              <label htmlFor="filter-language" className="text-[13px] text-muted-foreground">
                Language
              </label>
              <select
                id="filter-language"
                value={filters.language}
                onChange={(e) => selectLanguage(e.target.value)}
                className="select-control w-full"
              >
                <option value="">All languages</option>
                {usedLanguages.map((lang) => (
                  <option key={lang} value={lang}>
                    {formatLanguageLabel(lang)}
                  </option>
                ))}
              </select>
            </div>
            <div className="space-y-1">
              <label htmlFor="filter-symbol" className="text-[13px] text-muted-foreground">
                Symbol type
              </label>
              <select
                id="filter-symbol"
                value={filters.symbol_type}
                onChange={(e) => setFilters((f) => ({ ...f, symbol_type: e.target.value }))}
                className="select-control w-full"
              >
                <option value="">All symbols</option>
                {symbolOptions.map((symType) => (
                  <option key={symType} value={symType}>
                    {formatSymbolLabel(symType)}
                  </option>
                ))}
              </select>
            </div>
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                className="h-4 w-4 accent-primary"
                checked={filters.include_tests}
                onChange={(e) => setFilters((f) => ({ ...f, include_tests: e.target.checked }))}
              />
              Include test files
            </label>
          </fieldset>
        </section>

        <section
          aria-label="Chat"
          className="order-1 flex h-[72dvh] min-h-0 min-w-0 flex-col lg:order-2 lg:h-auto"
        >
          <div
            ref={scrollRef}
            onScroll={(e) => {
              const el = e.currentTarget;
              followRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60;
            }}
            className="min-h-0 flex-1 overflow-y-auto px-4 py-5 md:px-6"
          >
            <div className="mx-auto max-w-[72ch] space-y-6">
              {messages.length === 0 && !isStreaming && commitSha && (
                <div className="pt-8">
                  <h1 className="text-xl font-semibold tracking-tight">
                    Ask about {repo.full_name}
                  </h1>
                  <p className="mt-2 text-sm text-muted-foreground">
                    Answers come from the indexed code. Select a highlighted citation to read the
                    lines it refers to.
                  </p>
                </div>
              )}

              {messages.map((msg) => (
                <Message key={msg.message_id} message={msg} onSelectCitation={openCitation} />
              ))}

              {isStreaming && (
                <div className="space-y-3">
                  <StructuredSectionContent content={streamingContent} />
                  <p role="status" className="text-[13px] text-muted-foreground">
                    {STAGE_LABELS[stage] ?? "Working..."}
                  </p>
                </div>
              )}
            </div>
          </div>

          <form
            onSubmit={(event) => {
              event.preventDefault();
              void submitQuestion();
            }}
            className="px-4 pb-4 md:px-6"
          >
            <div className="mx-auto max-w-[72ch] space-y-2">
              {chatError && <ErrorNotice>{chatError}</ErrorNotice>}
              <div className="flex items-end gap-2 rounded-lg border border-input bg-card p-2 focus-within:ring-2 focus-within:ring-ring">
                <textarea
                  aria-label="Ask a question about the repository"
                  rows={2}
                  maxLength={4000}
                  placeholder="Where is the JWT created?"
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  onKeyDown={handleKeyDown}
                  disabled={!commitSha}
                  className="max-h-48 flex-1 resize-none bg-transparent px-1.5 py-1 text-[15px] leading-normal outline-none ring-0 [field-sizing:content] placeholder:text-muted-foreground focus-visible:ring-0 focus-visible:ring-offset-0 disabled:opacity-50"
                />
                {isStreaming ? (
                  <Button
                    type="button"
                    size="icon"
                    variant="outline"
                    onClick={() => abortRef.current?.abort("stopped")}
                    aria-label="Stop streaming"
                    title="Stop"
                  >
                    <Square className="h-4 w-4" />
                  </Button>
                ) : (
                  <Button
                    type="submit"
                    size="icon"
                    disabled={!question.trim() || !commitSha}
                    aria-label="Send question"
                    title="Send"
                  >
                    <Send className="h-4 w-4" />
                  </Button>
                )}
              </div>
            </div>
          </form>
        </section>

        <section
          aria-label="Evidence and source"
          className="order-2 flex h-[60dvh] min-h-0 min-w-0 flex-col border-t bg-card lg:order-3 lg:h-auto lg:border-l lg:border-t-0"
        >
          <div className="flex gap-1 border-b p-2">
            <Button
              size="sm"
              variant={rightTab === "evidence" ? "secondary" : "ghost"}
              aria-pressed={rightTab === "evidence"}
              onClick={() => setRightTab("evidence")}
            >
              Evidence ({contextChunks.length})
            </Button>
            <Button
              size="sm"
              variant={rightTab === "source" ? "secondary" : "ghost"}
              aria-pressed={rightTab === "source"}
              onClick={() => setRightTab("source")}
            >
              Source Viewer
            </Button>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto">
            {rightTab === "source" ? (
              <SourceViewer
                repoId={repoId}
                commitSha={commitSha}
                source={selectedSource}
                emptyMessage="Select a citation or a piece of evidence to open those lines here."
              />
            ) : contextChunks.length === 0 ? (
              <p className="p-4 text-sm text-muted-foreground">
                The code used to answer your question is listed here.
              </p>
            ) : (
              <ul className="divide-y">
                {contextChunks.map((chunk) => (
                  <li key={chunk.chunk_id}>
                    <button
                      type="button"
                      onClick={() =>
                        openCitation({
                          filePath: chunk.file_path,
                          startLine: chunk.start_line,
                          endLine: chunk.end_line,
                        })
                      }
                      className="block w-full px-4 py-3 text-left hover:bg-accent focus-visible:ring-inset"
                    >
                      <span className="flex items-baseline justify-between gap-3">
                        <span className="min-w-0 break-all font-mono text-[13px] font-medium">
                          {symbolPath(chunk)}
                        </span>
                        {chunk.relation && (
                          <span className="shrink-0 text-xs text-muted-foreground">
                            {RELATION_LABELS[chunk.relation] ?? chunk.relation}
                          </span>
                        )}
                      </span>
                      <span className="block break-all font-mono text-xs text-muted-foreground">
                        {chunk.file_path}:{chunk.start_line}-{chunk.end_line}
                      </span>
                      <span className="mt-1.5 line-clamp-4 whitespace-pre font-mono text-xs leading-normal">
                        {chunk.content}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
