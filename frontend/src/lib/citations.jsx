import { Fragment, memo, useMemo } from "react";

import { splitPath } from "@/lib/format";

// Keep in step with `_PATH_CHAR` in backend/app/retrieval/citation_validator.py
const PATH_CHAR = String.raw`(?:[A-Za-z0-9_.\-/\\@+$~()]|\[[A-Za-z0-9_.\-]+\])`;
const PATH = `(?:${PATH_CHAR}+?\\.[A-Za-z0-9]+|(?:${PATH_CHAR}+?/)?(?:Dockerfile|README))`;
const REFERENCE_SPLIT_RE = new RegExp(
  `(\\[(?:${PATH}:\\d+(?:-\\d+)?|unverified:[^\\]\\s]+(?:\\][^\\]\\s]*)?)\\])`,
  "g",
);
const CITATION_RE = new RegExp(`^\\[(${PATH}):(\\d+)(?:-(\\d+))?\\]$`);
const UNVERIFIED_RE = /^\[unverified:(.+)\]$/;
const INLINE_FORMAT_RE = /(\*\*.+?\*\*|`[^`]+`)/g;

function renderInlineFormatting(text, keyPrefix) {
  return String(text || "")
    .split(INLINE_FORMAT_RE)
    .filter(Boolean)
    .map((seg, idx) => {
      const key = `${keyPrefix}-${idx}`;
      if (seg.startsWith("**") && seg.endsWith("**") && seg.length > 4) {
        return (
          <strong key={key} className="font-semibold">
            {renderInlineFormatting(seg.slice(2, -2), key)}
          </strong>
        );
      }
      if (seg.startsWith("`") && seg.endsWith("`") && seg.length > 2) {
        return (
          <code key={key} className="break-words font-mono text-[0.9em] text-primary">
            {seg.slice(1, -1)}
          </code>
        );
      }
      return seg;
    });
}

function CitationButton({ filePath, startLine, endLine, onSelect, showFolder = false }) {
  const lines = endLine === startLine ? `${startLine}` : `${startLine}-${endLine}`;
  const { folder, name } = splitPath(filePath);
  return (
    <button
      type="button"
      onClick={() => onSelect({ filePath, startLine, endLine })}
      aria-label={`Open ${filePath}:${lines}`}
      title={`${filePath}:${lines}`}
      className="inline break-all rounded-sm bg-cite px-1 text-left font-mono text-[0.86em] text-cite-foreground underline-offset-2 hover:underline"
    >
      {showFolder && <span className="opacity-75">{folder}</span>}
      {name}:{lines}
    </button>
  );
}

export function formatTextWithCitations(content, citations, onSelectCitation) {
  const verified = new Set(
    (citations || []).map((cit) => `${cit.file_path}:${cit.start_line}-${cit.end_line}`),
  );

  return String(content || "")
    .split(REFERENCE_SPLIT_RE)
    .filter(Boolean)
    .map((part, idx) => {
      const unverified = UNVERIFIED_RE.exec(part);
      if (unverified) {
        return (
          <span
            key={idx}
            className="break-all font-mono text-[0.86em] text-muted-foreground"
            title="This location does not exist in the indexed code"
          >
            {unverified[1]} (unverified)
          </span>
        );
      }
      const match = CITATION_RE.exec(part);
      if (!match) return renderInlineFormatting(part, `p-${idx}`);

      const filePath = match[1].replace(/\\/g, "/");
      const startLine = Number(match[2]);
      const endLine = Number(match[3] || match[2]);
      if (!verified.has(`${filePath}:${startLine}-${endLine}`)) {
        return (
          <span key={idx} className="break-all font-mono text-[0.86em] text-muted-foreground">
            {part}
          </span>
        );
      }
      return (
        <CitationButton
          key={idx}
          filePath={filePath}
          startLine={startLine}
          endLine={endLine}
          onSelect={onSelectCitation}
        />
      );
    });
}

/** Every location an answer cites, with full paths. */
export function CitationList({ citations, onSelectCitation }) {
  if (!citations?.length) return null;
  return (
    <details className="text-sm">
      <summary className="w-fit cursor-pointer text-[13px] text-muted-foreground hover:text-foreground">
        {citations.length === 1 ? "1 cited location" : `${citations.length} cited locations`}
      </summary>
      <ul className="mt-2 space-y-1.5">
        {citations.map((cit, idx) => (
          <li key={`${cit.file_path}-${cit.start_line}-${idx}`}>
            <CitationButton
              filePath={cit.file_path}
              startLine={cit.start_line}
              endLine={cit.end_line}
              onSelect={onSelectCitation}
              showFolder
            />
            {cit.symbol_name && (
              <span className="ml-2 break-all font-mono text-xs text-muted-foreground">
                {cit.symbol_name}
              </span>
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}

const FENCE_RE = /^\s*```/;
const HEADING_RE = /^#{1,6}\s+(.+?)\s*#*$/;
const LIST_ITEM_RE = /^(\s*)(?:[-*+]|(\d+)[.)])\s+(.+)$/;
const TABLE_ROW_RE = /^\s*\|.*\|\s*$/;
const TABLE_RULE_RE = /^\s*\|(?:\s*:?-+:?\s*\|)+\s*$/;
const RULE_RE = /^\s*(?:-{3,}|\*{3,})\s*$/;

function splitTableRow(line) {
  return line
    .trim()
    .slice(1, -1)
    .split(/(?<!\\)\|/)
    .map((cell) => cell.trim().replace(/\\\|/g, "|"));
}

/** Split the Markdown that the models write into blocks. An open code fence runs to the end. */
export function parseBlocks(markdown) {
  const lines = String(markdown || "").split(/\r?\n/);
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];

    if (FENCE_RE.test(line)) {
      const language = line.trim().slice(3).trim().toLowerCase();
      const code = [];
      i += 1;
      while (i < lines.length && !FENCE_RE.test(lines[i])) code.push(lines[i++]);
      i += 1;
      blocks.push({ type: "code", language, text: code.join("\n") });
      continue;
    }
    if (!line.trim() || RULE_RE.test(line)) {
      i += 1;
      continue;
    }
    const heading = HEADING_RE.exec(line.trim());
    if (heading) {
      blocks.push({ type: "heading", text: heading[1] });
      i += 1;
      continue;
    }
    if (TABLE_ROW_RE.test(line) && TABLE_RULE_RE.test(lines[i + 1] ?? "")) {
      const rows = [];
      const head = splitTableRow(line);
      i += 2;
      while (i < lines.length && TABLE_ROW_RE.test(lines[i])) rows.push(splitTableRow(lines[i++]));
      blocks.push({ type: "table", head, rows });
      continue;
    }
    if (LIST_ITEM_RE.test(line)) {
      const items = [];
      while (i < lines.length) {
        const item = LIST_ITEM_RE.exec(lines[i]);
        if (item) {
          items.push({
            indent: item[1].replace(/\t/g, "    ").length,
            number: item[2] ? Number(item[2]) : null,
            text: item[3],
          });
        } else if (!lines[i].trim()) {
          // A blank line ends the list unless another item follows
          let next = i;
          while (next < lines.length && !lines[next].trim()) next += 1;
          if (!LIST_ITEM_RE.test(lines[next] ?? "")) break;
        } else if (/^\s+\S/.test(lines[i]) && !FENCE_RE.test(lines[i])) {
          items[items.length - 1].text += ` ${lines[i].trim()}`;
        } else {
          break;
        }
        i += 1;
      }
      blocks.push({ type: "list", items });
      continue;
    }
    blocks.push({ type: "paragraph", text: line.trim() });
    i += 1;
  }
  return blocks;
}

function renderList(items, renderText, keyPrefix) {
  const base = items[0].indent;
  const groups = [];
  for (const item of items) {
    // Items indented less than the first one still belong to this level
    if (item.indent > base + 1 && groups.length > 0) {
      groups[groups.length - 1].children.push(item);
    } else {
      groups.push({ item, children: [] });
    }
  }
  const ordered = items[0].number !== null;
  const Tag = ordered ? "ol" : "ul";
  return (
    <Tag
      key={keyPrefix}
      start={ordered ? items[0].number : undefined}
      className={
        ordered
          ? "list-decimal space-y-1.5 pl-6 marker:text-muted-foreground"
          : "list-disc space-y-1.5 pl-5 marker:text-muted-foreground"
      }
    >
      {groups.map(({ item, children }, idx) => (
        <li key={`${keyPrefix}-${idx}`}>
          {renderText(item.text)}
          {children.length > 0 && (
            <div className="mt-1.5">{renderList(children, renderText, `${keyPrefix}-${idx}`)}</div>
          )}
        </li>
      ))}
    </Tag>
  );
}

export const StructuredSectionContent = memo(function StructuredSectionContent({
  content,
  citations,
  onSelectCitation,
  diagram = null,
}) {
  const blocks = useMemo(() => parseBlocks(content), [content]);
  // `diagram` replaces the first Mermaid block, so it stays under its own heading
  const diagramIndex = diagram ? blocks.findIndex((block) => block.language === "mermaid") : -1;
  if (blocks.length === 0) return diagram;

  const renderText = (text) => formatTextWithCitations(text, citations, onSelectCitation);

  return (
    <div className="space-y-3 break-words text-[15px] leading-relaxed">
      {diagramIndex === -1 && diagram}
      {blocks.map((block, idx) => {
        if (idx === diagramIndex) return <Fragment key={idx}>{diagram}</Fragment>;
        if (block.type === "code") {
          return (
            <pre
              key={idx}
              className="overflow-x-auto rounded-md bg-secondary p-3 font-mono text-[13px] leading-normal"
            >
              {block.text}
            </pre>
          );
        }
        if (block.type === "heading") {
          return (
            <h3 key={idx} className="pt-3 text-[15px] font-semibold first:pt-0">
              {renderText(block.text)}
            </h3>
          );
        }
        if (block.type === "table") {
          return (
            <div key={idx} className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-sm">
                <thead>
                  <tr>
                    {block.head.map((cell, c) => (
                      <th key={c} className="border-b border-input py-1.5 pr-4 font-semibold">
                        {renderText(cell)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {block.rows.map((row, r) => (
                    <tr key={r}>
                      {row.map((cell, c) => (
                        <td key={c} className="border-b py-1.5 pr-4 align-top">
                          {renderText(cell)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }
        if (block.type === "list") return renderList(block.items, renderText, `list-${idx}`);
        return <p key={idx}>{renderText(block.text)}</p>;
      })}
    </div>
  );
});
