const LANGUAGE_LABELS = {
  python: "Python",
  javascript: "JavaScript",
  typescript: "TypeScript",
  java: "Java",
  json: "JSON",
  markdown: "Markdown",
  yaml: "YAML",
  toml: "TOML",
  xml: "XML",
  dockerfile: "Dockerfile",
  text: "Text",
};

const SYMBOL_LABELS = {
  function: "Function",
  method: "Method",
  class: "Class",
  interface: "Interface",
  module: "Module",
};

export function formatLanguageLabel(language) {
  if (!language) return "All languages";
  return (
    LANGUAGE_LABELS[language.toLowerCase()] ||
    language.charAt(0).toUpperCase() + language.slice(1)
  );
}

export function formatSymbolLabel(symbolType) {
  if (!symbolType) return "All symbols";
  return (
    SYMBOL_LABELS[symbolType.toLowerCase()] ||
    symbolType.charAt(0).toUpperCase() + symbolType.slice(1)
  );
}

export function getRepoUsedLanguages(repo, files = []) {
  const ordered = [];
  const seen = new Set();

  for (const lang of Object.keys(repo?.languages || {})) {
    if (lang && !seen.has(lang)) {
      seen.add(lang);
      ordered.push(lang);
    }
  }
  for (const file of files || []) {
    const lang = file?.language;
    if (lang && !seen.has(lang)) {
      seen.add(lang);
      ordered.push(lang);
    }
  }
  return ordered;
}

export function getRepoUsedSymbolTypes(files = [], selectedLanguage = "") {
  const seen = new Set();
  for (const file of files || []) {
    if (selectedLanguage && file?.language !== selectedLanguage) {
      continue;
    }
    for (const sym of file?.symbols || []) {
      if (sym?.symbol_type) {
        seen.add(sym.symbol_type);
      }
    }
  }
  return Array.from(seen);
}

export function mapMonacoLanguage(language) {
  if (language === "python") return "python";
  if (language === "typescript") return "typescript";
  if (language === "javascript") return "javascript";
  if (language === "java") return "java";
  if (language === "json") return "json";
  if (language === "yaml") return "yaml";
  if (language === "xml") return "xml";
  if (language === "markdown") return "markdown";
  if (language === "dockerfile") return "dockerfile";
  return "plaintext";
}

const CITATION_SPLIT_RE =
  /(\[(?:[A-Za-z0-9_.\-/\\]+?\.[A-Za-z0-9]+|(?:[A-Za-z0-9_.\-/\\]+?\/)?(?:Dockerfile|README)):\d+(?:-\d+)?\])/g;

const CITATION_MATCH_RE =
  /^\[((?:[A-Za-z0-9_.\-/\\]+?\.[A-Za-z0-9]+)|(?:(?:[A-Za-z0-9_.\-/\\]+?\/)?(?:Dockerfile|README))):(\d+)(?:-(\d+))?\]$/;

const INLINE_FORMAT_RE = /(\*\*[^*]+\*\*|`[^`]+`)/g;
const MERMAID_BLOCK_RE = /```mermaid[\s\S]*?```/gi;

function renderInlineFormatting(text, keyPrefix) {
  const segments = String(text || "").split(INLINE_FORMAT_RE);
  return segments.map((seg, idx) => {
    if (seg.startsWith("**") && seg.endsWith("**") && seg.length > 4) {
      return (
        <strong key={`${keyPrefix}-b-${idx}`} className="font-semibold text-foreground">
          {seg.slice(2, -2)}
        </strong>
      );
    }
    if (seg.startsWith("`") && seg.endsWith("`") && seg.length > 2) {
      return (
        <code
          key={`${keyPrefix}-c-${idx}`}
          className="rounded bg-secondary px-1.5 py-0.5 font-mono text-[12px] text-foreground"
        >
          {seg.slice(1, -1)}
        </code>
      );
    }
    return <span key={`${keyPrefix}-t-${idx}`}>{seg}</span>;
  });
}

export function formatTextWithCitations(content, citations, onSelectCitation) {
  const verifiedMap = new Map();
  for (const cit of citations || []) {
    verifiedMap.set(`${cit.file_path}:${cit.start_line}-${cit.end_line}`, cit);
    if (cit.start_line === cit.end_line) {
      verifiedMap.set(`${cit.file_path}:${cit.start_line}`, cit);
    }
  }

  const parts = String(content || "").split(CITATION_SPLIT_RE);
  return parts.map((part, idx) => {
    const match = CITATION_MATCH_RE.exec(part);
    if (!match) {
      return <span key={idx}>{renderInlineFormatting(part, `p-${idx}`)}</span>;
    }
    const filePath = match[1].replace(/\\/g, "/");
    const startLine = Number(match[2]);
    const endLine = Number(match[3] || match[2]);
    const matched =
      verifiedMap.get(`${filePath}:${startLine}-${endLine}`) ||
      verifiedMap.get(`${filePath}:${startLine}`);

    if (!matched) {
      return (
        <span key={idx} className="font-mono text-xs text-muted-foreground">
          {part}
        </span>
      );
    }

    return (
      <button
        key={idx}
        type="button"
        onClick={() => onSelectCitation({ filePath, startLine, endLine })}
        className="mx-0.5 inline-flex items-center rounded border border-primary/40 bg-primary/15 px-1.5 py-0.5 font-mono text-[11px] text-primary transition-colors hover:bg-primary/25"
        title={`Open ${filePath} lines ${startLine}-${endLine}`}
      >
        {filePath}:{startLine}
        {endLine !== startLine ? `-${endLine}` : ""}
      </button>
    );
  });
}

export function StructuredSectionContent({
  content,
  citations,
  onSelectCitation,
  stripMermaid = false,
}) {
  const raw = stripMermaid ? String(content || "").replace(MERMAID_BLOCK_RE, "").trim() : String(content || "");
  if (!raw) return null;

  const lines = raw.split(/\r?\n/);
  const elements = [];
  let listItems = [];
  let listOrdered = false;
  let codeLines = null;

  const flushList = (key) => {
    if (listItems.length === 0) return;
    const Tag = listOrdered ? "ol" : "ul";
    elements.push(
      <Tag
        key={key}
        className={
          listOrdered
            ? "ml-5 list-decimal space-y-1.5 text-sm leading-relaxed"
            : "ml-5 list-disc space-y-1.5 text-sm leading-relaxed"
        }
      >
        {listItems.map((item, idx) => (
          <li key={`${key}-li-${idx}`}>
            {formatTextWithCitations(item, citations, onSelectCitation)}
          </li>
        ))}
      </Tag>,
    );
    listItems = [];
  };

  lines.forEach((line, idx) => {
    const trimmed = line.trim();

    if (trimmed.startsWith("```")) {
      flushList(`list-before-code-${idx}`);
      if (codeLines === null) {
        codeLines = [];
      } else {
        elements.push(
          <pre
            key={`code-${idx}`}
            className="overflow-x-auto rounded-md border bg-secondary/40 p-3 font-mono text-xs"
          >
            {codeLines.join("\n")}
          </pre>,
        );
        codeLines = null;
      }
      return;
    }

    if (codeLines !== null) {
      codeLines.push(line);
      return;
    }

    if (!trimmed) {
      flushList(`list-gap-${idx}`);
      return;
    }

    const headingMatch = /^(#{2,4})\s+(.+)$/.exec(trimmed);
    if (headingMatch) {
      flushList(`list-heading-${idx}`);
      elements.push(
        <h4 key={`h-${idx}`} className="pt-2 text-sm font-semibold text-foreground">
          {formatTextWithCitations(headingMatch[2], citations, onSelectCitation)}
        </h4>,
      );
      return;
    }

    const bulletMatch = /^[-*]\s+(.+)$/.exec(trimmed);
    if (bulletMatch) {
      if (listOrdered && listItems.length > 0) flushList(`list-switch-${idx}`);
      listOrdered = false;
      listItems.push(bulletMatch[1]);
      return;
    }

    const orderedMatch = /^\d+[.)]\s+(.+)$/.exec(trimmed);
    if (orderedMatch) {
      if (!listOrdered && listItems.length > 0) flushList(`list-switch-${idx}`);
      listOrdered = true;
      listItems.push(orderedMatch[1]);
      return;
    }

    flushList(`list-p-${idx}`);
    elements.push(
      <p key={`p-${idx}`} className="text-sm leading-relaxed text-foreground/90">
        {formatTextWithCitations(trimmed, citations, onSelectCitation)}
      </p>,
    );
  });

  flushList("list-end");

  return <div className="space-y-2">{elements}</div>;
}
