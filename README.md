# Repo Explainer

**Repo Explainer** lets you connect any public GitHub repository, inspect its code and dependencies, generate a 6-section grounded explanation (including a Mermaid architecture diagram), and ask follow-up questions backed by file and line citations.

---

## 1. Architecture

Repo Explainer is split into a **React (JavaScript) frontend**, a **FastAPI (Python) backend**, and **MongoDB** storage:

```text
React + Vite UI (frontend/)
  ├── RepositoriesPage.jsx  ──▶ Connect repo & start indexing
  ├── ExplainPage.jsx       ──▶ 6-section explanation + Mermaid diagram + Monaco viewer
  ├── ExplorerPage.jsx      ──▶ Browse files, README, manifests, AST symbols
  └── ChatPage.jsx          ──▶ Follow-up RAG questions (SSE streaming)
          │
          ▼  JSON / SSE over HTTP (/api/v1)
FastAPI Backend (backend/app/)
  ├── api/v1/               ──▶ Auth, Repositories, Explain, Chat routes
  ├── ingestion/ & parser/  ──▶ Secret filter, README/manifest capture, Tree-sitter AST
  ├── chunker/ & embeddings/──▶ Logical symbol chunks + OpenAI/Gemini vectors
  ├── retrieval/            ──▶ Vector + keyword hybrid search & citation validation
  └── services/             ──▶ RepositoryService, IngestionService, ExplainService, ChatService
          │
          ▼  PyMongo AsyncMongoClient
MongoDB (users, repositories, file_metadata, code_chunks, jobs, explanations, conversations)
```

- **Untrusted Code Isolation:** Repository source files, comments, and READMEs are wrapped inside `<untrusted_repository_code>` tags so the LLM treats repo text purely as data and never follows instructions written inside a repository.
- **Configured Model Names:**
  - **OpenAI:** `gpt-6-luna` (chat) and `text-embedding-3-small` (embeddings). `gpt-6-luna` is OpenAI's replacement for `gpt-4o-mini`, which shuts down on Jan 14, 2027. If your `.env` sets `OPENAI_CHAT_MODEL=gpt-4o-mini`, change or remove that line.
  - **Gemini:** `gemini-3.5-flash-lite` (chat, replacing deprecated `gemini-2.5-flash`) and `gemini-embedding-001` (embeddings, replacing retired `text-embedding-004`).

---

## 2. Two Main Workflows

### Workflow 1: Connect & Index a Repository
1. User logs in (JWT bearer token) and submits a public GitHub URL (`https://github.com/owner/repo` or `owner/repo`) to `POST /api/v1/repositories/connect`.
2. User clicks **Index Repository** (`POST /api/v1/repositories/{repo_id}/index`), which queues `IngestionService.run_github_index_job` using FastAPI `BackgroundTasks`.
3. The backend downloads the branch tarball safely (blocking path traversal), filters out `.git`, `node_modules`, `.env`, binaries, oversized files, and files matching secret patterns, and saves:
   - Source files (`.py`, `.js`, `.jsx`, `.ts`, `.tsx`, `.java`) parsed with **Tree-sitter** into class/function chunks, plus module chunks for code outside them (routes, constants, scripts), and vector embeddings.
   - **README** and **manifest files** (`package.json`, `requirements.txt`, `pyproject.toml`, `pom.xml`, `Dockerfile`, `docker-compose.yml`) saved in `file_metadata` and chunked so citations can point to them.
4. Unchanged files across commits are reused by `contentHash` (incremental indexing). Chunks that have no vector yet, for example after a rate limit, are embedded on the next run. Index data of the previous commit is removed once the new one is stored. Raise `INDEX_VERSION` in `ingestion_service.py` when you change parsing or chunking.

### Workflow 2: Explain & Ask Follow-Up Questions
1. On **Explain Repo**, clicking **Generate Explanation** calls `POST /api/v1/repositories/{repo_id}/explain`.
2. `ExplainService.generate_explanation` runs **6 separate LLM calls**—one per section (**Overview**, **Tech Stack**, **Architecture**, **Workflows**, **APIs**, **Main Functions**), three at a time—sending only the relevant files and symbols for each section.
3. Every inline `[filePath:startLine-endLine]` citation is checked by `validate_citations` against MongoDB `file_metadata`. Missing facts are reported as `"not found"` instead of guessed, and bad citations are marked `[unverified:...]`.
4. The Architecture section extracts a `mermaid` flowchart diagram, and the finished 6 sections are cached in MongoDB per `(repoId, commitSha)` (`GET /api/v1/repositories/{repo_id}/explanation`).
5. Clicking **Ask Follow-up Questions** opens **Chat**, which runs `HybridRetriever` (vector similarity + keyword matching + symbol/test expansion) and streams a cited answer via SSE (`POST /api/v1/chat`). Clicking any citation opens those exact lines in Monaco Editor.

---

## 3. API Endpoints (`/api/v1`)

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/health` | Check API, MongoDB connection, and LLM key readiness |
| `POST` | `/api/v1/auth/register` | Create user account (Argon2 hash) and return JWT |
| `POST` | `/api/v1/auth/login` | Verify password and return JWT |
| `POST` | `/api/v1/auth/logout` | Acknowledge sign-out |
| `GET` | `/api/v1/auth/me` | Return current authenticated user |
| `POST` | `/api/v1/repositories/connect` | Validate public GitHub repo URL and save connection |
| `GET` | `/api/v1/repositories` | List repositories owned by current user |
| `GET` | `/api/v1/repositories/{repo_id}` | Get one repository's metadata |
| `GET` | `/api/v1/repositories/{repo_id}/branches` | List GitHub branches for the repository |
| `PATCH` | `/api/v1/repositories/{repo_id}/branch` | Change active branch |
| `POST` | `/api/v1/repositories/{repo_id}/index` | Start background indexing via `BackgroundTasks` |
| `GET` | `/api/v1/repositories/{repo_id}/status` | Check indexing status and latest job progress |
| `GET` | `/api/v1/repositories/{repo_id}/files` | List indexed source, README, and manifest files |
| `GET` | `/api/v1/repositories/{repo_id}/files/content` | Get one file's text, imports, symbols, and chunks |
| `POST` | `/api/v1/repositories/{repo_id}/explain` | Generate and save the 6-section explanation |
| `GET` | `/api/v1/repositories/{repo_id}/explanation` | Fetch cached explanation for current commit |
| `POST` | `/api/v1/chat` | Ask a follow-up question (SSE stream or JSON) |
| `GET` | `/api/v1/conversations` | List saved chat conversations |
| `GET` | `/api/v1/conversations/{conversation_id}` | Load messages and citations of one conversation |
| `DELETE` | `/api/v1/conversations/{conversation_id}` | Delete a conversation |

---

## 4. Main Functions & Classes (Plain English)

- **`discover_source_files` (`backend/app/ingestion/discovery.py`)**: Walks the extracted repo folder, skips ignored directories (`node_modules`, `.git`, `dist`, etc.), blocks `.env`/private keys/secret patterns, and classifies source files, READMEs, and manifest files.
- **`parse_source_file` (`backend/app/parser/ast_parser.py`)**: Uses Tree-sitter to read Python, JavaScript, TypeScript, and Java code into exact classes, functions, methods, imports, and line numbers.
- **`build_code_chunks` (`backend/app/chunker/code_chunker.py`)**: Turns parsed symbols (or README/manifest documents) into bounded chunks with line numbers; splits extra-long functions with small overlaps.
- **`IngestionService.run_github_index_job` / `index_directory` (`backend/app/services/ingestion_service.py`)**: Downloads the GitHub tarball, runs discovery + parsing + chunking + embeddings, reuses unchanged files from the previous commit, and saves everything to MongoDB.
- **`ExplainService.generate_explanation` (`backend/app/services/explain_service.py`)**: Runs `_select_section_context` for each of the 6 sections so the LLM only sees relevant files/symbols, sends 1 LLM call per section, validates citations with `validate_citations`, extracts the Mermaid diagram, and caches the result in MongoDB.
- **`HybridRetriever.retrieve` (`backend/app/retrieval/hybrid_retriever.py`)**: Finds the best code chunks for a user's follow-up question by combining embedding cosine similarity and keyword matching.
- **`validate_citations` (`backend/app/retrieval/citation_validator.py`)**: Checks every `[filePath:start-end]` citation against real indexed files and line counts, attaching code snippets or replacing bad references with `[unverified:...]`.
- **`ChatService.stream_answer` (`backend/app/services/chat_service.py`)**: Retrieves context chunks, builds the untrusted-data prompt, streams tokens over Server-Sent Events, validates citations, and saves chat history.

---

## 5. Setup & Running Tests

1. Copy `.env.example` to `.env` and set `MONGODB_URI`, `JWT_SECRET_KEY`, and either `OPENAI_API_KEY` or `GEMINI_API_KEY`.
2. **Backend:**
   ```bash
   cd backend
   uv sync --extra dev
   uv run uvicorn app.main:app --reload --port 8000
   ```
   Run backend tests, lint, and type checks:
   ```bash
   cd backend
   .venv/Scripts/python.exe -m pytest -v
   .venv/Scripts/python.exe -m ruff check .
   .venv/Scripts/python.exe -m mypy app tests
   ```
3. **Frontend:**
   ```bash
   cd frontend
   npm install
   npm run dev
   ```
   Run frontend tests, lint, and build:
   ```bash
   cd frontend
   npm test
   npm run lint
   npm run build
   ```
