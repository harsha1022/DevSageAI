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

export function formatLines(startLine, endLine) {
  return startLine === endLine ? `line ${startLine}` : `lines ${startLine}-${endLine}`;
}

export function symbolPath(chunk) {
  const [name, part] = chunk.symbol_name.split("#part");
  // A split class or function names itself as its parent
  const path =
    chunk.parent_symbol && chunk.parent_symbol !== name ? `${chunk.parent_symbol}.${name}` : name;
  return part ? `${path} (part ${part})` : path;
}

export function splitPath(filePath) {
  const cut = filePath.lastIndexOf("/");
  return { folder: filePath.slice(0, cut + 1), name: filePath.slice(cut + 1) };
}
