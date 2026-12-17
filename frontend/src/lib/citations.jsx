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
      return <span key={idx}>{part}</span>;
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
