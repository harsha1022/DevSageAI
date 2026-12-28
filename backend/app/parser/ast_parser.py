"""Tree-sitter AST parser extracting imports, classes, functions, and methods."""

from dataclasses import dataclass

import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser


@dataclass(frozen=True)
class ExtractedSymbol:
    """An AST symbol with exact 1-indexed line boundaries."""

    symbol_name: str
    symbol_type: str
    parent_symbol: str | None
    start_line: int
    end_line: int
    content: str


@dataclass(frozen=True)
class ParsedFile:
    """Structured AST extraction result for one source file."""

    imports: list[str]
    symbols: list[ExtractedSymbol]


_LANGUAGES: dict[str, Language] = {
    "python": Language(tree_sitter_python.language()),
    "javascript": Language(tree_sitter_javascript.language()),
    "typescript": Language(tree_sitter_typescript.language_typescript()),
    "tsx": Language(tree_sitter_typescript.language_tsx()),
    "java": Language(tree_sitter_java.language()),
}


def _node_text(source_bytes: bytes, node: Node) -> str:
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _slice_lines(lines: list[str], start_line: int, end_line: int) -> str:
    return "\n".join(lines[start_line - 1 : end_line])


def _get_parser(language: str, file_path: str) -> Parser | None:
    key = "tsx" if language == "typescript" and file_path.lower().endswith(".tsx") else language
    lang = _LANGUAGES.get(key)
    if lang is None:
        return None
    return Parser(lang)


def parse_source_file(*, language: str, file_path: str, content: str) -> ParsedFile:
    """Parse source code with Tree-sitter and extract imports and logical symbols."""
    parser = _get_parser(language, file_path)
    if parser is None:
        return ParsedFile(imports=[], symbols=[])

    source_bytes = content.encode("utf-8")
    lines = content.splitlines()
    tree = parser.parse(source_bytes)
    root = tree.root_node

    if language == "python":
        return _extract_python(root, source_bytes, lines)
    if language in {"javascript", "typescript"}:
        return _extract_js_ts(root, source_bytes, lines)
    if language == "java":
        return _extract_java(root, source_bytes, lines)
    return ParsedFile(imports=[], symbols=[])


_JS_FUNCTION_TYPES = {"arrow_function", "function_expression", "generator_function"}


def _js_function_value(node: Node | None) -> Node | None:
    """Return `node` if it is a function, or a wrapper call around one (e.g. `memo(() => ...)`)."""
    if node is None:
        return None
    if node.type in _JS_FUNCTION_TYPES:
        return node
    if node.type == "call_expression":
        callee = node.child_by_field_name("function")
        arguments = node.child_by_field_name("arguments")
        # Only direct wrappers count; `items.map(() => ...)` is a computed value, not a function
        if callee is not None and arguments is not None and arguments.named_children:
            name = (callee.text or b"").decode("utf-8", errors="replace").rsplit(".", 1)[-1]
            if name in {"memo", "forwardRef", "useCallback", "asyncHandler", "debounce"}:
                return _js_function_value(arguments.named_children[0])
    return None


def _extract_python(root: Node, source_bytes: bytes, lines: list[str]) -> ParsedFile:
    imports: list[str] = []
    symbols: list[ExtractedSymbol] = []

    def add_symbol(
        *,
        name: str,
        symbol_type: str,
        parent: str | None,
        outer_node: Node,
    ) -> None:
        start_line = outer_node.start_point.row + 1
        end_line = outer_node.end_point.row + 1
        symbols.append(
            ExtractedSymbol(
                symbol_name=name,
                symbol_type=symbol_type,
                parent_symbol=parent,
                start_line=start_line,
                end_line=end_line,
                content=_slice_lines(lines, start_line, end_line),
            )
        )

    def handle_class(class_node: Node, outer_node: Node) -> None:
        name_node = class_node.child_by_field_name("name")
        class_name = _node_text(source_bytes, name_node) if name_node else "<anonymous_class>"
        add_symbol(name=class_name, symbol_type="class", parent=None, outer_node=outer_node)

        body = class_node.child_by_field_name("body")
        if body is None:
            return
        for child in body.children:
            if child.type == "function_definition":
                fn_name_node = child.child_by_field_name("name")
                fn_name = _node_text(source_bytes, fn_name_node) if fn_name_node else "<method>"
                add_symbol(name=fn_name, symbol_type="method", parent=class_name, outer_node=child)
            elif child.type == "decorated_definition":
                defn = child.child_by_field_name("definition")
                if defn is not None and defn.type == "function_definition":
                    fn_name_node = defn.child_by_field_name("name")
                    fn_name = _node_text(source_bytes, fn_name_node) if fn_name_node else "<method>"
                    add_symbol(
                        name=fn_name,
                        symbol_type="method",
                        parent=class_name,
                        outer_node=child,
                    )

    for node in root.children:
        if node.type in {"import_statement", "import_from_statement"}:
            imports.append(_node_text(source_bytes, node).strip())
        elif node.type == "class_definition":
            handle_class(node, node)
        elif node.type == "function_definition":
            name_node = node.child_by_field_name("name")
            fn_name = _node_text(source_bytes, name_node) if name_node else "<function>"
            add_symbol(name=fn_name, symbol_type="function", parent=None, outer_node=node)
        elif node.type == "decorated_definition":
            defn = node.child_by_field_name("definition")
            if defn is None:
                continue
            if defn.type == "class_definition":
                handle_class(defn, node)
            elif defn.type == "function_definition":
                name_node = defn.child_by_field_name("name")
                fn_name = _node_text(source_bytes, name_node) if name_node else "<function>"
                add_symbol(name=fn_name, symbol_type="function", parent=None, outer_node=node)

    return ParsedFile(imports=imports, symbols=symbols)


def _extract_js_ts(root: Node, source_bytes: bytes, lines: list[str]) -> ParsedFile:
    imports: list[str] = []
    symbols: list[ExtractedSymbol] = []

    def add_symbol(
        *,
        name: str,
        symbol_type: str,
        parent: str | None,
        outer_node: Node,
    ) -> None:
        start_line = outer_node.start_point.row + 1
        end_line = outer_node.end_point.row + 1
        symbols.append(
            ExtractedSymbol(
                symbol_name=name,
                symbol_type=symbol_type,
                parent_symbol=parent,
                start_line=start_line,
                end_line=end_line,
                content=_slice_lines(lines, start_line, end_line),
            )
        )

    def handle_class(class_node: Node, outer_node: Node) -> None:
        name_node = class_node.child_by_field_name("name")
        class_name = _node_text(source_bytes, name_node) if name_node else "<anonymous_class>"
        add_symbol(name=class_name, symbol_type="class", parent=None, outer_node=outer_node)

        body = class_node.child_by_field_name("body")
        if body is None:
            return
        for member in body.children:
            if member.type == "method_definition":
                m_name_node = member.child_by_field_name("name")
                m_name = _node_text(source_bytes, m_name_node) if m_name_node else "<method>"
                add_symbol(name=m_name, symbol_type="method", parent=class_name, outer_node=member)
            elif member.type in {"field_definition", "public_field_definition"}:
                # Class fields holding functions: `handleClick = () => {...}`
                m_name_node = member.child_by_field_name("name") or member.child_by_field_name(
                    "property"
                )
                if m_name_node is not None and _js_function_value(
                    member.child_by_field_name("value")
                ):
                    add_symbol(
                        name=_node_text(source_bytes, m_name_node),
                        symbol_type="method",
                        parent=class_name,
                        outer_node=member,
                    )

    def handle_assignment(statement: Node) -> None:
        """Index `res.send = function () {}`, `module.exports = ...` and similar assignments."""
        node = statement.named_children[0] if statement.named_children else None
        targets: list[str] = []
        while node is not None and node.type == "assignment_expression":
            left = node.child_by_field_name("left")
            if left is not None:
                targets.append(_node_text(source_bytes, left))
            node = node.child_by_field_name("right")
        if not targets or node is None:
            return
        # In `exports = module.exports = fn`, or `app.del = app.delete = fn`, the last name is used
        if node.type == "class":
            handle_class(node, statement)
        elif _js_function_value(node) is not None:
            add_symbol(
                name=targets[-1],
                symbol_type="function",
                parent=None,
                outer_node=statement,
            )

    def handle_declaration(decl_node: Node, outer_node: Node) -> None:
        if decl_node.type in {"class_declaration", "abstract_class_declaration"}:
            handle_class(decl_node, outer_node)
        elif decl_node.type in {"function_declaration", "generator_function_declaration"}:
            name_node = decl_node.child_by_field_name("name")
            fn_name = _node_text(source_bytes, name_node) if name_node else "<function>"
            add_symbol(name=fn_name, symbol_type="function", parent=None, outer_node=outer_node)
        elif decl_node.type in {"interface_declaration", "type_alias_declaration"}:
            name_node = decl_node.child_by_field_name("name")
            type_name = _node_text(source_bytes, name_node) if name_node else "<type>"
            symbol_type = "interface" if decl_node.type == "interface_declaration" else "class"
            add_symbol(name=type_name, symbol_type=symbol_type, parent=None, outer_node=outer_node)
        elif decl_node.type in {"lexical_declaration", "variable_declaration"}:
            for child in decl_node.children:
                if child.type == "variable_declarator":
                    val_node = child.child_by_field_name("value")
                    name_node = child.child_by_field_name("name")
                    if _js_function_value(val_node) is not None and name_node is not None:
                        add_symbol(
                            name=_node_text(source_bytes, name_node),
                            symbol_type="function",
                            parent=None,
                            outer_node=outer_node,
                        )

    for node in root.children:
        if node.type == "import_statement":
            imports.append(_node_text(source_bytes, node).strip())
        elif node.type == "export_statement":
            decl = node.child_by_field_name("declaration")
            default_value = node.child_by_field_name("value")
            if decl is not None:
                handle_declaration(decl, node)
            elif _js_function_value(default_value) is not None:
                add_symbol(name="default", symbol_type="function", parent=None, outer_node=node)
            elif default_value is not None and default_value.type == "class":
                handle_class(default_value, node)
        elif node.type == "expression_statement":
            handle_assignment(node)
        else:
            handle_declaration(node, node)

    return ParsedFile(imports=imports, symbols=symbols)


def _extract_java(root: Node, source_bytes: bytes, lines: list[str]) -> ParsedFile:
    imports: list[str] = []
    symbols: list[ExtractedSymbol] = []

    def add_symbol(
        *,
        name: str,
        symbol_type: str,
        parent: str | None,
        outer_node: Node,
    ) -> None:
        start_line = outer_node.start_point.row + 1
        end_line = outer_node.end_point.row + 1
        symbols.append(
            ExtractedSymbol(
                symbol_name=name,
                symbol_type=symbol_type,
                parent_symbol=parent,
                start_line=start_line,
                end_line=end_line,
                content=_slice_lines(lines, start_line, end_line),
            )
        )

    def handle_type(type_node: Node) -> None:
        name_node = type_node.child_by_field_name("name")
        type_name = _node_text(source_bytes, name_node) if name_node else "<anonymous_type>"
        symbol_type = "interface" if type_node.type == "interface_declaration" else "class"
        add_symbol(name=type_name, symbol_type=symbol_type, parent=None, outer_node=type_node)

        body = type_node.child_by_field_name("body")
        if body is None:
            return
        for member in body.children:
            if member.type in {"method_declaration", "constructor_declaration"}:
                m_name_node = member.child_by_field_name("name")
                m_name = _node_text(source_bytes, m_name_node) if m_name_node else "<method>"
                add_symbol(name=m_name, symbol_type="method", parent=type_name, outer_node=member)
            elif member.type in {
                "class_declaration",
                "interface_declaration",
                "enum_declaration",
                "record_declaration",
            }:
                handle_type(member)

    for node in root.children:
        if node.type == "import_declaration":
            imports.append(_node_text(source_bytes, node).strip())
        elif node.type in {
            "class_declaration",
            "interface_declaration",
            "enum_declaration",
            "record_declaration",
        }:
            handle_type(node)

    return ParsedFile(imports=imports, symbols=symbols)
