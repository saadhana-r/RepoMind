"""Turns per-file parse results into a repository-wide dependency graph."""
import posixpath
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass

from app.services.parser import CODE_LANGUAGES, Import, Parsed

JS = {"javascript", "typescript", "tsx"}
_JS_EXT = [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".d.ts"]
# Method names too common to link by name alone.
_COMMON = {
    "append", "extend", "update", "remove", "insert", "clear", "close", "open", "read", "write", "keys",
    "values", "items", "join", "split", "strip", "format", "replace", "find", "filter", "reduce", "forEach",
    "push", "slice", "splice", "concat", "includes", "indexOf", "then", "catch", "finally", "call", "apply",
    "bind", "toString", "equals", "hashCode", "size", "length", "isEmpty", "contains", "copy", "count",
    "index", "sort", "start", "stop", "send", "next", "done", "test", "match", "exec", "encode", "decode",
    "lower", "upper", "startswith", "endswith", "startsWith", "endsWith", "trim", "parse", "stringify",
    "emit", "execute", "commit", "print", "println", "info", "warn", "error", "debug", "stream", "collect",
    "exists", "delete", "create", "setdefault", "wait", "result", "submit", "fetch", "json", "text",
}


@dataclass(frozen=True)
class GraphEdge:
    kind: str
    src: str
    dst: str
    src_symbol: int | None
    dst_symbol: int | None
    line: int
    exact: bool = True


def family(language: str) -> str:
    return "js" if language in JS else language


class GraphBuilder:
    def __init__(self, files: dict[str, tuple[str, Parsed]]):
        self.files = {p: v for p, v in files.items() if v[0] in CODE_LANGUAGES}
        self.paths = set(self.files)
        self.external: Counter[str] = Counter()
        self.modules: dict[str, list[str]] = defaultdict(list)      # python module -> paths
        self.java_classes: dict[str, str] = {}                      # package.Class -> path
        self.top: dict[str, dict[str, int]] = {}                    # path -> top-level name -> symbol
        self.methods: dict[tuple[str, str], list[tuple[str, int]]] = defaultdict(list)
        self.members: dict[tuple[str, int], dict[str, int]] = defaultdict(dict)
        self.qualified: dict[str, dict[str, int]] = {}              # path -> "Class.method" -> symbol
        self.bindings: dict[str, dict[str, tuple[str, str]]] = {}   # path -> local name -> (path, export)
        self.imports: dict[str, dict[str, int]] = {}                # path -> imported path -> line
        self._index()

    def _index(self):
        for path, (language, parsed) in self.files.items():
            top = self.top[path] = {}
            qualified = self.qualified[path] = {}
            for i, s in enumerate(parsed.symbols):
                qualified.setdefault(s.qualname, i)
                if s.parent is None and s.kind != "method":
                    top.setdefault(s.name, i)
                elif s.parent is None:  # assigned to an object: `res.json = function () {}`
                    self.methods[family(language), s.name].append((path, i))
                else:
                    self.members[path, s.parent].setdefault(s.name, i)
                    if s.kind == "method":
                        self.methods[family(language), s.name].append((path, i))
            if language == "python":
                self._index_python(path)
            elif language == "java":
                for name in top:
                    self.java_classes[f"{parsed.package}.{name}".lstrip(".")] = path

    def _index_python(self, path: str):
        parts = path.removesuffix(".py").split("/")
        if parts[-1] == "__init__":
            parts.pop()
        for i in range(len(parts)):
            # A leading folder may be a source root only if it isn't itself a package.
            if i and "/".join([*parts[:i], "__init__.py"]) in self.paths:
                break
            self.modules[".".join(parts[i:])].append(path)

    # -- import resolution -------------------------------------------------
    def _python_module(self, module: str, level: int, importer: str) -> str | None:
        if level:
            base = importer.split("/")[:-1]
            base = base[: len(base) - (level - 1)] if level > 1 else base
            target = "/".join([*base, *(module.split(".") if module else [])])
            return next((p for p in (f"{target}.py", f"{target}/__init__.py".lstrip("/")) if p in self.paths), None)
        candidates = self.modules.get(module, [])
        if module in sys.stdlib_module_names:
            folder = posixpath.dirname(importer)
            candidates = [c for c in candidates if posixpath.dirname(c) == folder]
        # With several matches, take the one sharing the longest path with the importer.
        return max(candidates, key=lambda c: len(posixpath.commonprefix([c, importer])), default=None)

    def _js_module(self, module: str, importer: str) -> str | None:
        if module.startswith("."):
            bases = [posixpath.normpath(posixpath.join(posixpath.dirname(importer), module))]
        elif module.startswith(("@/", "~/")):
            rest, folder, bases = module[2:], posixpath.dirname(importer), []
            while True:
                bases += [posixpath.join(folder, "src", rest), posixpath.join(folder, rest)]
                if not folder:
                    break
                folder = posixpath.dirname(folder)
        else:
            return None
        for base in bases:
            stem = re.sub(r"\.[cm]?jsx?$", "", base)
            for candidate in [base, *(stem + e for e in _JS_EXT), *(base + e for e in _JS_EXT),
                              *(f"{base}/index{e}" for e in _JS_EXT)]:
                if candidate in self.paths:
                    return candidate
        return None

    def _resolve_imports(self, path: str, language: str, parsed: Parsed):
        bindings, imported = self.bindings.setdefault(path, {}), self.imports.setdefault(path, {})

        def link(target: str | None, line: int):
            if target and target != path:
                imported.setdefault(target, line)

        for imp in parsed.imports:
            if language == "python":
                self._bind_python(imp, path, bindings, link)
            elif language == "java":
                self._bind_java(imp, bindings, link)
            else:
                target = self._js_module(imp.module, path)
                link(target, imp.line)
                if target:
                    for local, original in imp.names.items():
                        bindings[local] = (target, original)
                elif not imp.module.startswith((".", "@/", "~/")):
                    parts = imp.module.split("/")
                    self.external["/".join(parts[:2]) if imp.module.startswith("@") else parts[0]] += 1
        if language == "java":
            # Classes of the same package are visible without an import.
            for type_name in {*(t for t in parsed.var_types.values() if t), *(c.name for c in parsed.calls),
                              *(c.receiver for c in parsed.calls if c.receiver), *(b for s in parsed.symbols for b in s.bases)}:
                target = self.java_classes.get(f"{parsed.package}.{type_name}".lstrip("."))
                if target and target != path and type_name not in bindings:
                    bindings[type_name] = (target, type_name)
                    link(target, 1)

    def _bind_python(self, imp: Import, path: str, bindings, link):
        module = self._python_module(imp.module, imp.level, path)
        if "*" in imp.names.values():  # import a.b [as c]
            link(module, imp.line)
            if module:
                for local in imp.names:
                    bindings[local] = (module, "*")
        else:
            resolved = module is not None
            for local, original in imp.names.items():
                submodule = self._python_module(f"{imp.module}.{original}".lstrip("."), imp.level, path)
                if submodule and not (module and original in self.top.get(module, {})):
                    bindings[local] = (submodule, "*")
                    link(submodule, imp.line)
                    resolved = True
                elif module:
                    bindings[local] = (module, original)
                    link(module, imp.line)
            if not imp.names:
                link(module, imp.line)
            if resolved:
                return
        if not module and not imp.level:
            root = imp.module.split(".")[0]
            if root and root not in sys.stdlib_module_names:
                self.external[root] += 1

    def _bind_java(self, imp: Import, bindings, link):
        if imp.module.endswith(".*"):
            package = imp.module[:-2]
            for full, target in self.java_classes.items():
                if full.rpartition(".")[0] == package:
                    bindings.setdefault(full.rpartition(".")[2], (target, full.rpartition(".")[2]))
                    link(target, imp.line)
            return
        parts = imp.module.split(".")
        for end in (len(parts), len(parts) - 1):  # the second form is a static import
            if target := self.java_classes.get(".".join(parts[:end])):
                bindings[parts[-1]] = (target, parts[-1])
                link(target, imp.line)
                return
        if parts[0] not in {"java", "javax", "jakarta"}:
            self.external[".".join(parts[:3])] += 1

    # -- symbol resolution ---------------------------------------------------
    def _export(self, path: str, name: str, depth: int = 0) -> tuple[str, int] | None:
        """Find `name` in a file, following re-exports."""
        if name in self.top[path]:
            return path, self.top[path][name]
        if depth < 4 and name in self.bindings.get(path, {}):
            target, original = self.bindings[path][name]
            if original != "*" and target != path:
                return self._export(target, original, depth + 1)
        if name == "default":
            symbols = self.files[path][1].symbols
            stem = posixpath.basename(path).split(".")[0]
            tops = self.top[path]
            declared = self.files[path][1].default_export
            if declared:
                return self._export(path, declared, depth + 1) if declared != "default" else None
            if stem in tops:
                return path, tops[stem]
            if len(tops) == 1:
                index = next(iter(tops.values()))
                return (path, index) if symbols[index].kind != "interface" else None
        return None

    def _name(self, path: str, name: str) -> tuple[str, int] | None:
        return self._export(path, name)

    def _member(self, path: str, cls: int, name: str, seen: set | None = None) -> tuple[str, int] | None:
        """Find a method on a class or its base classes."""
        seen = seen or set()
        if (path, cls) in seen:
            return None
        seen.add((path, cls))
        if name in self.members[path, cls]:
            return path, self.members[path, cls][name]
        symbol = self.files[path][1].symbols[cls]
        if (assigned := self.qualified[path].get(f"{symbol.qualname}.{name}")) is not None:
            return path, assigned
        for base in self.files[path][1].symbols[cls].bases:
            if (found := self._name(path, base)) and (hit := self._member(*found, name, seen)):
                return hit
        return None

    def _resolve_call(self, path: str, language: str, parsed: Parsed, call) -> tuple[tuple[str, int], bool] | None:
        symbols, receiver = parsed.symbols, call.receiver
        if receiver is None:
            scope = call.caller
            while scope is not None:  # nested functions
                if symbols[scope].kind != "class" and call.name in self.members[path, scope]:
                    return (path, self.members[path, scope][call.name]), True
                scope = symbols[scope].parent
            hit = self._name(path, call.name)
            return (hit, True) if hit else None

        enclosing = call.caller
        while enclosing is not None and symbols[enclosing].kind not in {"class", "interface", "enum"}:
            enclosing = symbols[enclosing].parent
        if receiver in {"self", "this", "cls", "super()", "super"} and enclosing is not None:
            if receiver.startswith("super"):
                for base in symbols[enclosing].bases:
                    if (found := self._name(path, base)) and (hit := self._member(*found, call.name)):
                        return hit, True
                return None
            if hit := self._member(path, enclosing, call.name):
                return hit, True
        holder = receiver
        if receiver == "this" and call.caller is not None:
            holder = symbols[call.caller].qualname.rpartition(".")[0]
        if holder and (hit := self.qualified[path].get(f"{holder}.{call.name}")) is not None:
            return (path, hit), True
        bound = self.bindings.get(path, {}).get(receiver)
        if bound and bound[1] == "*":
            hit = self._export(bound[0], call.name)
            return (hit, True) if hit else None
        type_name = parsed.var_types.get(re.sub(r"^(self|this)\.", "", receiver)) or receiver
        if (found := self._name(path, type_name)) and self.files[found[0]][1].symbols[found[1]].kind != "function":
            hit = self._member(*found, call.name)
            return (hit, True) if hit else None
        # Unknown receiver: accept only a distinctive name defined exactly once.
        candidates = self.methods.get((family(language), call.name), [])
        if len(candidates) == 1 and len(call.name) > 4 and call.name not in _COMMON and not call.name.startswith("__"):
            return candidates[0], False
        return None

    def build(self) -> list[GraphEdge]:
        for path, (language, parsed) in self.files.items():
            self._resolve_imports(path, language, parsed)
        edges: dict[tuple, GraphEdge] = {}
        for path, (language, parsed) in self.files.items():
            for target, line in self.imports[path].items():
                edges["import", path, target] = GraphEdge("import", path, target, None, None, line)
            for i, symbol in enumerate(parsed.symbols):
                for base in symbol.bases:
                    if (hit := self._name(path, base)) and hit != (path, i):
                        edges["inherit", path, i, *hit] = GraphEdge("inherit", path, hit[0], i, hit[1], symbol.start)
            for call in parsed.calls:
                resolved = self._resolve_call(path, language, parsed, call)
                if resolved and resolved[0] != (path, call.caller):
                    (target, index), exact = resolved
                    key = ("call", path, call.caller, target, index)
                    if key not in edges or (exact and not edges[key].exact):
                        edges[key] = GraphEdge("call", path, target, call.caller, index, call.line, exact)
        return list(edges.values())
