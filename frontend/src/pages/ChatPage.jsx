import Editor from "@monaco-editor/react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  AlertTriangle,
  Bot,
  Code2,
  FileCode2,
  FolderGit2,
  Layers,
  MessageSquarePlus,
  Send,
  Square,
  Trash2,
  User,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  formatLanguageLabel,
  formatSymbolLabel,
  formatTextWithCitations,
  getRepoUsedLanguages,
  getRepoUsedSymbolTypes,
  mapMonacoLanguage,
} from "@/lib/citations";
import { deleteConversation, getConversation, listConversations, streamChat } from "@/services/chat";
import { getIndexedFileContent, listIndexedFiles, listRepositories } from "@/services/repositories";
import { useThemeStore } from "@/store/useThemeStore";

export function ChatPage() {
  const { repoId: routeRepoId } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const theme = useThemeStore((state) => state.theme);
  const editorRef = useRef(null);
  const abortRef = useRef(null);
  const bottomRef = useRef(null);

  const [activeConversationId, setActiveConversationId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [contextChunks, setContextChunks] = useState([]);
  const [question, setQuestion] = useState("");
  const [filters, setFilters] = useState({
    language: "",
    symbol_type: "",
    include_tests: true,
  });

  const [isStreaming, setIsStreaming] = useState(false);
  const [streamStage, setStreamStage] = useState(null);
  const [streamingContent, setStreamingContent] = useState("");
  const [chatError, setChatError] = useState(null);

  const [rightTab, setRightTab] = useState("evidence");
  const [selectedSource, setSelectedSource] = useState(null);

  const reposQuery = useQuery({
    queryKey: ["repositories"],
    queryFn: () => listRepositories(1, 50),
  });

  const indexedRepos = (reposQuery.data?.items ?? []).filter((r) => Boolean(r.current_commit_sha));
  const activeRepoId =
    routeRepoId || indexedRepos[0]?.repo_id || reposQuery.data?.items[0]?.repo_id || "";
  const activeRepo = reposQuery.data?.items.find((item) => item.repo_id === activeRepoId);

  const filesQuery = useQuery({
    queryKey: ["repo-files-all", activeRepoId],
    queryFn: () => listIndexedFiles(activeRepoId),
    enabled: Boolean(activeRepoId && activeRepo?.current_commit_sha),
  });

  const usedLanguages = getRepoUsedLanguages(activeRepo, filesQuery.data);
  const usedSymbolTypes = getRepoUsedSymbolTypes(filesQuery.data, filters.language);

  useEffect(() => {
    setFilters((prev) => {
      const nextLang =
        prev.language && !usedLanguages.includes(prev.language) ? "" : prev.language;
      const nextSym =
        prev.symbol_type && !usedSymbolTypes.includes(prev.symbol_type) ? "" : prev.symbol_type;
      if (nextLang === prev.language && nextSym === prev.symbol_type) return prev;
      return { ...prev, language: nextLang, symbol_type: nextSym };
    });
  }, [activeRepoId, usedLanguages, usedSymbolTypes]);

  const conversationsQuery = useQuery({
    queryKey: ["conversations", activeRepoId],
    queryFn: () => listConversations(activeRepoId),
    enabled: Boolean(activeRepoId),
  });

  const conversationDetailQuery = useQuery({
    queryKey: ["conversation-detail", activeConversationId],
    queryFn: () => getConversation(activeConversationId),
    enabled: Boolean(activeConversationId) && !isStreaming,
  });

  useEffect(() => {
    if (conversationDetailQuery.data && !isStreaming) {
      setMessages(conversationDetailQuery.data.messages);
      const lastAssistant = [...conversationDetailQuery.data.messages]
        .reverse()
        .find((m) => m.role === "assistant" && m.retrieved_chunks.length > 0);
      if (lastAssistant) {
        setContextChunks(lastAssistant.retrieved_chunks);
      }
    }
  }, [conversationDetailQuery.data, isStreaming]);

  const sourceFileQuery = useQuery({
    queryKey: ["chat-source-file", activeRepoId, selectedSource?.filePath],
    queryFn: () => getIndexedFileContent(activeRepoId, selectedSource.filePath),
    enabled: Boolean(activeRepoId && selectedSource?.filePath),
  });

  useEffect(() => {
    if (selectedSource && sourceFileQuery.data && editorRef.current) {
      editorRef.current.revealLineInCenter(selectedSource.startLine);
      editorRef.current.setSelection({
        startLineNumber: selectedSource.startLine,
        startColumn: 1,
        endLineNumber: selectedSource.endLine,
        endColumn: 1,
      });
    }
  }, [selectedSource, sourceFileQuery.data]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, streamingContent]);

  const deleteMutation = useMutation({
    mutationFn: deleteConversation,
    onSuccess: (_data, deletedId) => {
      if (activeConversationId === deletedId) {
        startNewConversation();
      }
      void queryClient.invalidateQueries({ queryKey: ["conversations", activeRepoId] });
    },
  });

  function startNewConversation() {
    abortRef.current?.abort();
    setActiveConversationId(null);
    setMessages([]);
    setContextChunks([]);
    setStreamingContent("");
    setStreamStage(null);
    setChatError(null);
  }

  function handleOpenCitation(target) {
    setSelectedSource(target);
    setRightTab("source");
  }

  async function submitQuestion() {
    const trimmed = question.trim();
    if (!trimmed || !activeRepoId || isStreaming) return;

    setChatError(null);
    setIsStreaming(true);
    setStreamStage("retrieving");
    setStreamingContent("");

    const optimisticUserMsg = {
      message_id: `local-${Date.now()}`,
      role: "user",
      content: trimmed,
      citations: [],
      retrieved_chunks: [],
      insufficient_evidence: false,
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, optimisticUserMsg]);
    setQuestion("");

    const controller = new AbortController();
    abortRef.current = controller;

    let convId = activeConversationId;
    let latestChunks = [];
    let accumulatedAnswer = "";
    let latestCitations = [];
    let insufficient = false;

    try {
      await streamChat(
        {
          repo_id: activeRepoId,
          message: trimmed,
          conversation_id: activeConversationId,
          filters: {
            language: filters.language || null,
            symbol_type: filters.symbol_type || null,
            include_tests: filters.include_tests ?? true,
          },
          stream: true,
        },
        {
          onStatus: (stage) => setStreamStage(stage),
          onRetrieval: (payload) => {
            convId = payload.conversation_id;
            setActiveConversationId(payload.conversation_id);
            latestChunks = payload.chunks;
            setContextChunks(payload.chunks);
          },
          onToken: (delta) => {
            accumulatedAnswer += delta;
            setStreamingContent(accumulatedAnswer);
          },
          onCitations: (payload) => {
            latestCitations = payload.citations;
            insufficient = payload.insufficient_evidence;
            accumulatedAnswer = payload.answer;
          },
          onDone: (payload) => {
            const assistantMsg = {
              message_id: payload.message_id,
              role: "assistant",
              content: accumulatedAnswer,
              citations: latestCitations,
              retrieved_chunks: latestChunks,
              insufficient_evidence: insufficient,
              created_at: new Date().toISOString(),
            };
            setMessages((prev) => [...prev, assistantMsg]);
            setStreamingContent("");
            setStreamStage(null);
            if (convId) {
              setActiveConversationId(convId);
            }
            void queryClient.invalidateQueries({ queryKey: ["conversations", activeRepoId] });
          },
          onError: (msg) => {
            setChatError(msg);
          },
        },
        controller.signal,
      );
    } catch (err) {
      if (err?.name !== "AbortError") {
        setChatError(err instanceof Error ? err.message : "Failed to stream response");
      }
    } finally {
      setIsStreaming(false);
      setStreamStage(null);
      abortRef.current = null;
    }
  }

  function handleFormSubmit(event) {
    event.preventDefault();
    void submitQuestion();
  }

  function handleTextareaKeyDown(event) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void submitQuestion();
    }
  }

  if (reposQuery.isLoading) {
    return <p className="text-sm text-muted-foreground">Loading repositories...</p>;
  }

  if (!reposQuery.data?.items.length) {
    return (
      <Card className="mx-auto max-w-2xl">
        <CardHeader>
          <CardTitle>No Repositories Connected</CardTitle>
          <CardDescription>
            Connect and index a public GitHub repository before starting AI Codebase Chat.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Button asChild size="sm">
            <Link to="/repositories">Go to Repositories</Link>
          </Button>
        </CardContent>
      </Card>
    );
  }

  return (
    <div className="flex h-[calc(100vh-7rem)] flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <FolderGit2 className="h-5 w-5 text-primary" />
          <select
            aria-label="Chat repository"
            value={activeRepoId}
            onChange={(e) => {
              startNewConversation();
              navigate(`/chat/${e.target.value}`);
            }}
            className="rounded-md border border-input bg-card px-3 py-1.5 text-sm font-medium"
          >
            {reposQuery.data.items.map((repo) => (
              <option key={repo.repo_id} value={repo.repo_id}>
                {repo.full_name} ({repo.selected_branch})
              </option>
            ))}
          </select>

          {activeRepo?.current_commit_sha ? (
            <Badge variant="secondary" className="font-mono text-xs">
              @{activeRepo.current_commit_sha.slice(0, 7)}
            </Badge>
          ) : (
            <Badge variant="warning">Not indexed</Badge>
          )}
        </div>

        <Button size="sm" variant="outline" onClick={startNewConversation}>
          <MessageSquarePlus className="h-4 w-4" />
          New Chat
        </Button>
      </div>

      {!activeRepo?.current_commit_sha && (
        <Card className="border-amber-500/40 bg-amber-500/10">
          <CardContent className="flex items-center justify-between p-3 text-xs text-amber-300">
            <span>This repository has not been indexed yet. Run indexing to enable RAG chat.</span>
            <Button asChild size="sm" variant="outline">
              <Link to="/repositories">Index Now</Link>
            </Button>
          </CardContent>
        </Card>
      )}

      <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-12">
        {/* Left Sidebar: Filters & Conversation History */}
        <Card className="flex min-h-0 flex-col lg:col-span-3">
          <CardHeader className="border-b px-4 py-3">
            <CardTitle className="text-sm">Filters & History</CardTitle>
          </CardHeader>
          <CardContent className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-3">
            <div className="space-y-2 rounded-md border bg-background/50 p-2.5 text-xs">
              <div className="space-y-1">
                <label htmlFor="filter-language" className="text-muted-foreground">
                  Language
                </label>
                <select
                  id="filter-language"
                  value={filters.language ?? ""}
                  onChange={(e) => setFilters((f) => ({ ...f, language: e.target.value }))}
                  className="w-full rounded border border-input bg-card px-2 py-1 text-xs"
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
                <label htmlFor="filter-symbol" className="text-muted-foreground">
                  Symbol type
                </label>
                <select
                  id="filter-symbol"
                  value={filters.symbol_type ?? ""}
                  onChange={(e) => setFilters((f) => ({ ...f, symbol_type: e.target.value }))}
                  className="w-full rounded border border-input bg-card px-2 py-1 text-xs"
                >
                  <option value="">All symbols</option>
                  {(usedSymbolTypes.length > 0 || filesQuery.data || filters.language
                    ? usedSymbolTypes
                    : ["function", "method", "class"]
                  ).map((symType) => (
                    <option key={symType} value={symType}>
                      {formatSymbolLabel(symType)}
                    </option>
                  ))}
                </select>
              </div>

              <label className="flex items-center gap-2 pt-1">
                <input
                  type="checkbox"
                  checked={filters.include_tests ?? true}
                  onChange={(e) => setFilters((f) => ({ ...f, include_tests: e.target.checked }))}
                />
                <span>Include test files</span>
              </label>
            </div>

            <div className="flex-1 space-y-1.5">
              <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Conversations
              </p>
              {conversationsQuery.isLoading ? (
                <p className="text-xs text-muted-foreground">Loading history...</p>
              ) : conversationsQuery.data && conversationsQuery.data.length > 0 ? (
                conversationsQuery.data.map((conv) => (
                  <div
                    key={conv.conversation_id}
                    className={`flex items-center justify-between rounded-md border px-2.5 py-2 text-xs transition-colors ${
                      activeConversationId === conv.conversation_id
                        ? "border-primary/50 bg-primary/10 text-primary"
                        : "bg-background/40 hover:bg-accent"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => {
                        setChatError(null);
                        setActiveConversationId(conv.conversation_id);
                      }}
                      className="min-w-0 flex-1 text-left"
                    >
                      <p className="truncate font-medium">{conv.title}</p>
                      <p className="text-[11px] text-muted-foreground">
                        {conv.message_count} messages
                      </p>
                    </button>
                    <button
                      type="button"
                      aria-label={`Delete conversation ${conv.title}`}
                      onClick={() => deleteMutation.mutate(conv.conversation_id)}
                      className="ml-2 text-muted-foreground hover:text-destructive"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))
              ) : (
                <p className="text-xs text-muted-foreground">No conversations yet.</p>
              )}
            </div>
          </CardContent>
        </Card>

        {/* Center Panel: Streaming Codebase Chat */}
        <Card className="flex min-h-0 flex-col lg:col-span-5">
          <CardHeader className="border-b px-4 py-3">
            <div className="flex items-center justify-between">
              <CardTitle className="text-sm">AI Codebase Chat</CardTitle>
              {streamStage && (
                <Badge variant="default" className="capitalize">
                  {streamStage}...
                </Badge>
              )}
            </div>
          </CardHeader>

          <CardContent className="flex min-h-0 flex-1 flex-col p-0">
            <div className="flex-1 space-y-4 overflow-y-auto p-4">
              {messages.length === 0 && !isStreaming && (
                <div className="flex h-full flex-col items-center justify-center text-center text-sm text-muted-foreground">
                  <Bot className="mb-2 h-8 w-8 text-primary/70" />
                  <p className="font-medium text-foreground">
                    Ask a question about {activeRepo?.full_name}
                  </p>
                  <p className="mt-1 max-w-sm text-xs">
                    Answers are grounded in Tree-sitter code chunks with clickable file and line
                    citations.
                  </p>
                </div>
              )}

              {messages.map((msg) => (
                <div
                  key={msg.message_id}
                  className={`flex gap-3 rounded-lg border p-3 text-sm ${
                    msg.role === "user" ? "bg-secondary/40" : "bg-background/60"
                  }`}
                >
                  <div className="mt-0.5 shrink-0">
                    {msg.role === "user" ? (
                      <User className="h-4 w-4 text-muted-foreground" />
                    ) : (
                      <Bot className="h-4 w-4 text-primary" />
                    )}
                  </div>
                  <div className="min-w-0 flex-1 space-y-2">
                    <div className="whitespace-pre-wrap leading-relaxed">
                      {msg.role === "assistant"
                        ? formatTextWithCitations(msg.content, msg.citations, handleOpenCitation)
                        : msg.content}
                    </div>

                    {msg.insufficient_evidence && (
                      <div className="flex items-center gap-1.5 text-xs text-amber-400">
                        <AlertTriangle className="h-3.5 w-3.5" />
                        <span>Insufficient repository evidence for full certainty.</span>
                      </div>
                    )}

                    {msg.citations.length > 0 && (
                      <div className="flex flex-wrap gap-1.5 border-t pt-2">
                        {msg.citations.map((cit, idx) => (
                          <button
                            key={`${cit.file_path}-${cit.start_line}-${idx}`}
                            type="button"
                            onClick={() =>
                              handleOpenCitation({
                                filePath: cit.file_path,
                                startLine: cit.start_line,
                                endLine: cit.end_line,
                              })
                            }
                            className="inline-flex items-center gap-1 rounded border border-primary/30 bg-primary/10 px-2 py-0.5 font-mono text-[11px] text-primary hover:bg-primary/20"
                          >
                            <FileCode2 className="h-3 w-3" />
                            <span>
                              {cit.file_path}:{cit.start_line}
                              {cit.end_line !== cit.start_line ? `-${cit.end_line}` : ""}
                            </span>
                            {cit.symbol_name && (
                              <span className="text-muted-foreground">({cit.symbol_name})</span>
                            )}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              ))}

              {isStreaming && (
                <div className="flex gap-3 rounded-lg border border-primary/30 bg-background/60 p-3 text-sm">
                  <Bot className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
                  <div className="min-w-0 flex-1 whitespace-pre-wrap leading-relaxed">
                    {streamingContent || "Retrieving relevant code chunks..."}
                  </div>
                </div>
              )}

              <div ref={bottomRef} />
            </div>

            {chatError && (
              <div
                role="alert"
                className="mx-4 mb-2 flex items-center gap-2 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive"
              >
                <AlertCircle className="h-4 w-4 shrink-0" />
                <span>{chatError}</span>
              </div>
            )}

            <form onSubmit={handleFormSubmit} className="border-t p-3">
              <div className="flex gap-2">
                <textarea
                  aria-label="Ask a question about the repository"
                  rows={2}
                  placeholder="Where is JWT generated? How does authentication work?"
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  onKeyDown={handleTextareaKeyDown}
                  disabled={!activeRepo?.current_commit_sha}
                  className="flex-1 resize-none rounded-md border border-input bg-background px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
                />
                {isStreaming ? (
                  <Button
                    type="button"
                    variant="destructive"
                    onClick={() => abortRef.current?.abort()}
                    aria-label="Stop streaming"
                  >
                    <Square className="h-4 w-4" />
                  </Button>
                ) : (
                  <Button
                    type="submit"
                    disabled={!question.trim() || !activeRepo?.current_commit_sha}
                    aria-label="Send question"
                  >
                    <Send className="h-4 w-4" />
                  </Button>
                )}
              </div>
            </form>
          </CardContent>
        </Card>

        {/* Right Panel: Retrieved Evidence & Monaco Citation Viewer */}
        <Card className="flex min-h-0 flex-col lg:col-span-4">
          <CardHeader className="border-b px-3 py-2">
            <div className="flex items-center gap-2">
              <Button
                size="sm"
                variant={rightTab === "evidence" ? "default" : "ghost"}
                onClick={() => setRightTab("evidence")}
              >
                <Layers className="h-3.5 w-3.5" />
                Evidence ({contextChunks.length})
              </Button>
              <Button
                size="sm"
                variant={rightTab === "source" ? "default" : "ghost"}
                onClick={() => setRightTab("source")}
              >
                <Code2 className="h-3.5 w-3.5" />
                Source Viewer
              </Button>
            </div>
          </CardHeader>

          <CardContent className="min-h-0 flex-1 overflow-y-auto p-0">
            {rightTab === "evidence" ? (
              <div className="space-y-2 p-3">
                {contextChunks.length > 0 ? (
                  contextChunks.map((chunk) => (
                    <button
                      key={chunk.chunk_id}
                      type="button"
                      onClick={() =>
                        handleOpenCitation({
                          filePath: chunk.file_path,
                          startLine: chunk.start_line,
                          endLine: chunk.end_line,
                        })
                      }
                      className="w-full rounded-md border bg-background/60 p-2.5 text-left text-xs transition-colors hover:border-primary/50 hover:bg-accent"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate font-mono font-medium">
                          {chunk.parent_symbol
                            ? `${chunk.parent_symbol}.${chunk.symbol_name}`
                            : chunk.symbol_name}
                        </span>
                        <div className="flex shrink-0 items-center gap-1">
                          <Badge variant="secondary" className="text-[10px]">
                            {chunk.source}
                          </Badge>
                          {chunk.relation && (
                            <Badge variant="outline" className="text-[10px]">
                              {chunk.relation}
                            </Badge>
                          )}
                        </div>
                      </div>
                      <p className="mt-1 truncate font-mono text-[11px] text-primary">
                        {chunk.file_path}:{chunk.start_line}-{chunk.end_line}
                      </p>
                      <pre className="mt-1.5 max-h-24 overflow-hidden rounded bg-secondary/40 p-1.5 font-mono text-[11px] text-muted-foreground">
                        {chunk.content}
                      </pre>
                    </button>
                  ))
                ) : (
                  <p className="p-2 text-xs text-muted-foreground">
                    Retrieved chunks, callers, and related tests appear here when you ask a
                    question.
                  </p>
                )}
              </div>
            ) : selectedSource ? (
              <div className="flex h-full flex-col">
                <div className="flex items-center justify-between border-b px-3 py-2 font-mono text-xs">
                  <span className="truncate">{selectedSource.filePath}</span>
                  <Badge variant="default" className="text-[11px]">
                    L{selectedSource.startLine}-L{selectedSource.endLine}
                  </Badge>
                </div>
                <div className="min-h-0 flex-1">
                  {sourceFileQuery.data ? (
                    <Editor
                      height="100%"
                      language={mapMonacoLanguage(sourceFileQuery.data.language)}
                      theme={theme === "dark" ? "vs-dark" : "light"}
                      value={sourceFileQuery.data.content}
                      onMount={(editor) => {
                        editorRef.current = editor;
                        editor.revealLineInCenter(selectedSource.startLine);
                        editor.setSelection({
                          startLineNumber: selectedSource.startLine,
                          startColumn: 1,
                          endLineNumber: selectedSource.endLine,
                          endColumn: 1,
                        });
                      }}
                      options={{
                        readOnly: true,
                        minimap: { enabled: false },
                        fontSize: 12,
                        scrollBeyondLastLine: false,
                      }}
                    />
                  ) : (
                    <p className="p-4 text-xs text-muted-foreground">
                      {sourceFileQuery.isLoading
                        ? "Loading source file..."
                        : "Unable to load cited file."}
                    </p>
                  )}
                </div>
              </div>
            ) : (
              <p className="p-4 text-xs text-muted-foreground">
                Click any citation pill or evidence chunk to open that exact file and line range in
                Monaco Editor.
              </p>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
