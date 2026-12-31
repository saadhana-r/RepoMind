"""Language-aware parsing with tree-sitter.

Every language is reduced to the same shape: symbols, imports, calls and variable
types. The graph builder and the chunker never need to know the language's syntax.
"""
import re
from dataclasses import dataclass, field
from functools import lru_cache

import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser


@dataclass
class Sym:
    name: str
    qualname: str
    kind: str  # function | method | class | interface | enum
    start: int
    end: int
    signature: str
    doc: str | None = None
    complexity: int = 1
    bases: list[str] = field(default_factory=list)
    parent: int | None = None  # index of the enclosing symbol


@dataclass
class Import:
    module: str
    line: int
    # local name -> exported name; "*" means the module itself
    names: dict[str, str] = field(default_factory=dict)
    level: int = 0  # leading dots of a Python relative import


@dataclass
class Call:
    name: str
    receiver: str | None
    line: int
    caller: int | None  # index into symbols; None at module level


@dataclass
class Parsed:
    symbols: list[Sym] = field(default_factory=list)
    imports: list[Import] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)
    var_types: dict[str, str | None] = field(default_factory=dict)  # None: conflicting types
    package: str = ""
    default_export: str = ""


_GRAMMARS = {
    "python": tree_sitter_python.language,
    "javascript": tree_sitter_javascript.language,
    "typescript": tree_sitter_typescript.language_typescript,
    "tsx": tree_sitter_typescript.language_tsx,
    "java": tree_sitter_java.language,
}
CODE_LANGUAGES = set(_GRAMMARS)

_CLASSES = {
    "class_definition": "class", "class_declaration": "class", "abstract_class_declaration": "class",
    "class": "class", "interface_declaration": "interface", "enum_declaration": "enum",
    "record_declaration": "class",
}
_FUNCTIONS = {
    "function_definition", "function_declaration", "generator_function_declaration",
    "method_definition", "method_declaration", "constructor_declaration",
}
_FUNCTION_VALUES = {"arrow_function", "function_expression", "generator_function"}
_BRANCHES = {
    "if_statement", "elif_clause", "for_statement", "for_in_statement", "enhanced_for_statement",
    "while_statement", "do_statement", "except_clause", "catch_clause", "conditional_expression",
    "ternary_expression", "boolean_operator", "case_clause", "switch_case", "switch_label",
    "for_in_clause", "if_clause",
}


@lru_cache
def _language(name: str) -> Language:
    return Language(_GRAMMARS[name]())


def _text(node: Node | None) -> str:
    return node.text.decode("utf-8", "replace") if node else ""


def _last_name(expr: str) -> str:
    """`a.b.Base<T>` -> `Base`"""
    return re.split(r"[<\[(]", expr)[0].strip().split(".")[-1]


class _Walker:
    def __init__(self, language: str):
        self.language = language
        self.python = language == "python"
        self.java = language == "java"
        self.out = Parsed()

    # -- symbols ---------------------------------------------------------
    def add_symbol(self, node: Node, name: str, kind: str, parent: int | None, span: Node | None = None) -> int:
        span = span or node
        symbols = self.out.symbols
        prefix = symbols[parent].qualname + "." if parent is not None else ""
        body = node.child_by_field_name("body")
        head = node.text[: body.start_byte - node.start_byte] if body else node.text
        signature = " ".join(head.decode("utf-8", "replace").split()).rstrip("{: ")[:300]
        symbols.append(Sym(
            name=name, qualname=prefix + name, kind=kind,
            start=span.start_point[0] + 1, end=span.end_point[0] + 1,
            signature=signature, doc=self.doc(node, span, body), parent=parent,
            bases=self.bases(node) if kind in {"class", "interface"} else [],
        ))
        return len(symbols) - 1

    def doc(self, node: Node, span: Node, body: Node | None) -> str | None:
        raw = ""
        if self.python:
            first = body.named_children[0] if body and body.named_children else None
            if first and first.type == "expression_statement" and first.named_children:
                first = first.named_children[0]
            if first and first.type == "string":
                raw = _text(first).strip("rRbBuUfF").strip("\"'")
        else:
            anchor = span
            if anchor.parent and anchor.parent.type == "export_statement":
                anchor = anchor.parent
            previous = anchor.prev_named_sibling
            if previous and previous.type in {"comment", "block_comment"} and _text(previous).startswith("/**"):
                raw = re.sub(r"^\s*/?\*+/?", "", _text(previous), flags=re.M).replace("*/", "")
        doc = raw.strip()
        return doc[:600] or None

    def bases(self, node: Node) -> list[str]:
        if self.python:
            args = node.child_by_field_name("superclasses")
            return [_last_name(_text(a)) for a in args.named_children if a.type in {"identifier", "attribute", "subscript"}] if args else []
        names: list[str] = []

        def collect(n: Node):
            for c in n.named_children:
                if c.type in {"identifier", "type_identifier", "member_expression", "generic_type", "scoped_type_identifier"}:
                    names.append(_last_name(_text(c)))
                elif c.type in {"extends_clause", "implements_clause", "type_list", "extends_type_clause"}:
                    collect(c)

        for child in node.children:
            if child.type in {"class_heritage", "superclass", "super_interfaces", "extends_interfaces", "extends_type_clause"}:
                collect(child)
        return names

    # -- main walk -------------------------------------------------------
    def walk(self, root: Node) -> Parsed:
        # An explicit stack: deeply nested sources would overflow recursion.
        stack: list[tuple[Node, int | None, int | None]] = [(root, None, None)]
        while stack:
            node, owner, function = stack.pop()
            owner, function = self.visit(node, owner, function)
            stack.extend((c, owner, function) for c in reversed(node.named_children))
        return self.out

    def visit(self, node: Node, owner: int | None, function: int | None):
        kind = node.type
        if kind in _CLASSES and (name := _text(node.child_by_field_name("name"))):
            index = self.add_symbol(node, name, _CLASSES[kind], owner, self.span(node))
            return index, index
        if kind in _FUNCTIONS and (name := _text(node.child_by_field_name("name"))):
            inside_class = owner is not None and self.out.symbols[owner].kind in {"class", "interface", "enum"}
            index = self.add_symbol(node, name, "method" if inside_class else "function", owner, self.span(node))
            return index, index
        if kind in {"variable_declarator", "public_field_definition", "field_definition"} and not self.java:
            value = node.child_by_field_name("value")
            target = node.child_by_field_name("name") or node.child_by_field_name("property")
            if value and target and target.type in {"identifier", "property_identifier", "private_property_identifier"}:
                if value.type in _FUNCTION_VALUES:
                    single = kind == "variable_declarator" and node.parent.named_child_count == 1
                    index = self.add_symbol(value, _text(target), "function" if kind == "variable_declarator" else "method",
                                            owner, node.parent if single else node)
                    self.out.symbols[index].signature = f"{_text(target)} = {self.out.symbols[index].signature}"[:300]
                    return index, index
                if value.type == "new_expression":
                    self.set_type(_text(target), _last_name(_text(value.child_by_field_name("constructor"))))

        if kind == "assignment_expression" and not self.java:
            # `res.json = function () {}` and `View.prototype.render = ...`
            left, value = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left and value and left.type == "member_expression" and value.type in _FUNCTION_VALUES:
                name = _text(left.child_by_field_name("property"))
                holder = _text(left.child_by_field_name("object")).removesuffix(".prototype")
                exported = holder in {"exports", "module.exports", "module"}
                if exported and name == "exports":
                    name = _text(value.child_by_field_name("name"))
                if name and len(holder) < 60:
                    span = node.parent if node.parent and node.parent.type == "expression_statement" else node
                    index = self.add_symbol(value, name, "function" if exported else "method", owner, span)
                    symbol = self.out.symbols[index]
                    if not exported and holder != "this":
                        symbol.qualname = f"{holder}.{name}"
                    symbol.signature = f"{_text(left)} = {symbol.signature}"[:300]
                    return index, index

        if kind in _BRANCHES and function is not None:
            self.out.symbols[function].complexity += 1
        elif kind == "binary_expression" and function is not None:
            if _text(node.child_by_field_name("operator")) in {"&&", "||", "??"}:
                self.out.symbols[function].complexity += 1
        self.imports(node)
        self.calls(node, function)
        self.types(node)
        return owner, function

    @staticmethod
    def span(node: Node) -> Node:
        """Include Python decorators in the symbol's lines."""
        parent = node.parent
        return parent if parent and parent.type == "decorated_definition" else node

    # -- variable types --------------------------------------------------
    def set_type(self, name: str, type_name: str):
        types = self.out.var_types
        if name and type_name:
            types[name] = type_name if types.get(name, type_name) == type_name else None

    def types(self, node: Node):
        kind = node.type
        if self.java and kind in {"field_declaration", "local_variable_declaration", "formal_parameter"}:
            type_name = _last_name(_text(node.child_by_field_name("type")))
            if kind == "formal_parameter":
                self.set_type(_text(node.child_by_field_name("name")), type_name)
            for child in node.children_by_field_name("declarator"):
                self.set_type(_text(child.child_by_field_name("name")), type_name)
        elif self.python and kind == "assignment":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            if left and right and right.type == "call":
                callee = _last_name(_text(right.child_by_field_name("function")))
                if callee[:1].isupper():
                    self.set_type(_text(left).removeprefix("self."), callee)
        elif self.python and kind == "typed_parameter" and node.named_children:
            self.set_type(_text(node.named_children[0]), _last_name(_text(node.child_by_field_name("type"))))
        elif kind in {"required_parameter", "optional_parameter"}:
            pattern, annotation = node.child_by_field_name("pattern"), node.child_by_field_name("type")
            if pattern and annotation:
                self.set_type(_text(pattern), _last_name(_text(annotation).lstrip(": ")))

    # -- calls -----------------------------------------------------------
    def calls(self, node: Node, function: int | None):
        name = receiver = None
        if node.type in {"call", "call_expression"}:
            target = node.child_by_field_name("function")
            if target is None:
                return
            if target.type == "identifier":
                name = _text(target)
            elif target.type in {"attribute", "member_expression"}:
                name = _text(target.child_by_field_name("attribute") or target.child_by_field_name("property"))
                obj = target.child_by_field_name("object")
                receiver = _text(obj) if obj and obj.end_byte - obj.start_byte < 80 else "?"
        elif node.type == "method_invocation":
            name = _text(node.child_by_field_name("name"))
            obj = node.child_by_field_name("object")
            receiver = (_text(obj)[:80] if obj else "this")
        elif node.type == "new_expression":
            name = _last_name(_text(node.child_by_field_name("constructor")))
        elif node.type == "object_creation_expression":
            name = _last_name(_text(node.child_by_field_name("type")))
        elif node.type in {"jsx_opening_element", "jsx_self_closing_element"}:
            tag = _text(node.child_by_field_name("name"))
            name = tag if tag[:1].isupper() and "." not in tag else None
        if name:
            self.out.calls.append(Call(name, receiver, node.start_point[0] + 1, function))

    # -- imports ---------------------------------------------------------
    def imports(self, node: Node):
        line, add = node.start_point[0] + 1, self.out.imports.append
        kind = node.type
        if self.python:
            if kind == "import_statement":
                for child in node.named_children:
                    if child.type == "aliased_import":
                        add(Import(_text(child.child_by_field_name("name")), line, {_text(child.child_by_field_name("alias")): "*"}))
                    elif child.type == "dotted_name":
                        add(Import(_text(child), line, {_text(child): "*"}))
            elif kind == "import_from_statement":
                module = node.child_by_field_name("module_name")
                raw = _text(module)
                names = {}
                for child in node.children_by_field_name("name"):
                    if child.type == "aliased_import":
                        names[_text(child.child_by_field_name("alias"))] = _text(child.child_by_field_name("name"))
                    else:
                        names[_text(child)] = _text(child)
                stripped = raw.lstrip(".")
                add(Import(stripped, line, names, len(raw) - len(stripped)))
        elif self.java:
            if kind == "package_declaration":
                self.out.package = _text(node.named_children[-1])
            elif kind == "import_declaration":
                target = _text(next((c for c in node.named_children if "identifier" in c.type), None))
                if any(c.type == "asterisk" for c in node.children):
                    target += ".*"
                add(Import(target, line, {target.split(".")[-1]: target.split(".")[-1]}))
        elif kind in {"import_statement", "export_statement"}:
            source = node.child_by_field_name("source")
            if source is None:
                if any(c.type == "default" for c in node.children):
                    declared = node.child_by_field_name("declaration")
                    value = node.child_by_field_name("value")
                    name = declared.child_by_field_name("name") if declared else value
                    if name and "identifier" in name.type:
                        self.out.default_export = _text(name)
                return
            names = {}
            pending = list(node.named_children)
            while pending:
                child = pending.pop()
                if child.type in {"import_clause", "named_imports", "export_clause"}:
                    pending.extend(child.named_children)
                elif child.type in {"import_specifier", "export_specifier"}:
                    original = _text(child.child_by_field_name("name"))
                    names[_text(child.child_by_field_name("alias")) or original] = original
                elif child.type == "namespace_import":
                    names[_text(child.named_children[0])] = "*"
                elif child.type == "identifier":
                    names[_text(child)] = "default"
            add(Import(_text(source).strip("'\"`"), line, names))
        elif kind == "call_expression":
            target, args = node.child_by_field_name("function"), node.child_by_field_name("arguments")
            if target and args and _text(target) in {"require", "import"} and args.named_child_count == 1:
                arg = args.named_children[0]
                if arg.type != "string":
                    return
                names = {}
                declarator = node.parent
                if declarator and declarator.type == "variable_declarator":
                    left = declarator.child_by_field_name("name")
                    if left.type == "identifier":
                        names[_text(left)] = "*"
                    else:
                        for item in left.named_children:
                            if item.type == "shorthand_property_identifier_pattern":
                                names[_text(item)] = _text(item)
                            elif item.type == "pair_pattern":
                                names[_text(item.child_by_field_name("value"))] = _text(item.child_by_field_name("key"))
                add(Import(_text(arg).strip("'\"`"), line, names))


def parse(source: str, language: str) -> Parsed:
    if language not in CODE_LANGUAGES:
        return Parsed()
    tree = Parser(_language(language)).parse(source.encode("utf-8"))
    return _Walker(language).walk(tree.root_node)
