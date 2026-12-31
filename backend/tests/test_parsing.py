import pytest

from app.services.chunker import MAX_CHARS, chunk_file, expand_identifiers
from app.services.github import RepoError, collect_files, parse_url
from app.services.graph import GraphBuilder
from app.services.insights import cycles
from app.services.parser import parse
from app.services.rag import check_citations
from app.services.retrieval import is_side


def edges_of(files):
    parsed = {path: (lang, parse(src, lang)) for path, (lang, src) in files.items()}

    def name(path, index):
        return f"{path}:{parsed[path][1].symbols[index].qualname}" if index is not None else path

    return {(e.kind, name(e.src, e.src_symbol), name(e.dst, e.dst_symbol)) for e in GraphBuilder(parsed).build()}


@pytest.mark.parametrize("url", [
    "https://github.com/pallets/flask", "github.com/pallets/flask/", "pallets/flask", "https://github.com/pallets/flask.git",
    "https://github.com/pallets/flask/tree/main/src", "https://github.com/pallets/flask?tab=readme",
])
def test_accepts_github_urls(url):
    assert parse_url(url) == ("pallets", "flask")


@pytest.mark.parametrize("url", [
    "https://gitlab.com/a/b", "https://evil.com/github.com/a/b", "--upload-pack=x/y", "file:///etc/passwd", "a/..", "flask",
    "https://github.com@evil.com/a/b", "ext::sh -c x/y",
])
def test_rejects_other_urls(url):
    with pytest.raises(RepoError):
        parse_url(url)


def test_python_graph():
    edges = edges_of({
        "src/pkg/__init__.py": ("python", "from .core import Engine\n"),
        "src/pkg/core.py": ("python", "import json\nfrom . import util\nclass Base:\n    def ping(self): pass\nclass Engine(Base):\n    def run(self):\n        util.helper()\n        self.ping()\n"),
        "src/pkg/util.py": ("python", "def helper(): pass\n"),
        "src/pkg/json/__init__.py": ("python", ""),
        "app.py": ("python", "from pkg import Engine\ne = Engine()\ndef main():\n    e.run()\n"),
    })
    core = "src/pkg/core.py"
    assert {
        ("import", "app.py", "src/pkg/__init__.py"), ("inherit", f"{core}:Engine", f"{core}:Base"),
        ("call", f"{core}:Engine.run", "src/pkg/util.py:helper"), ("call", f"{core}:Engine.run", f"{core}:Base.ping"),
        ("call", "app.py:main", f"{core}:Engine.run"),  # through the re-export and the variable's type
    } <= edges
    assert ("import", core, "src/pkg/json/__init__.py") not in edges  # `import json` is the standard library


def test_typescript_graph():
    edges = edges_of({
        "a.tsx": ("tsx", 'import B, {fmt as f} from "./b";\nimport {z} from "@/lib/z";\nexport const App = () => <B x={f(z())}/>;\n'),
        "b.ts": ("typescript", "export default function B(){}\nexport function fmt(){}\n"),
        "src/lib/z.ts": ("typescript", "export function z(){}\n"),
    })
    assert {("call", "a.tsx:App", "b.ts:B"), ("call", "a.tsx:App", "b.ts:fmt"), ("call", "a.tsx:App", "src/lib/z.ts:z")} <= edges


def test_commonjs_graph():
    edges = edges_of({
        "a.js": ("javascript", "const {go} = require('./b');\nconst c = require('./c');\nfunction main(){ go(); c.stop(); }\n"),
        "b.js": ("javascript", "function go(){}\nmodule.exports = {go};\n"), "c.js": ("javascript", "function stop(){}\n"),
    })
    assert {("call", "a.js:main", "b.js:go"), ("call", "a.js:main", "c.js:stop")} <= edges


def test_functions_assigned_to_objects():
    edges = edges_of({"r.js": ("javascript", """
var res = module.exports = {};
res.json = function json(x) { this.send(x); };
res.send = function (x) { return x; };
function View() {}
View.prototype.render = function () {};
function go() { const v = new View(); v.render(); res.json(1); }
exports.run = function () { go(); };
""")})
    assert {("call", "r.js:res.json", "r.js:res.send"), ("call", "r.js:go", "r.js:View.render"),
            ("call", "r.js:go", "r.js:res.json"), ("call", "r.js:run", "r.js:go")} <= edges


def test_only_top_level_folders_are_supporting_material():
    assert is_side("examples/a.py") and not is_side("src/main/java/org/x/samples/petclinic/Owner.java")


def test_java_graph():
    edges = edges_of({
        "A.java": ("java", "package x;\nimport y.S;\nclass A extends P { private S svc; void m(){ svc.save(); n(); } void n(){} }"),
        "P.java": ("java", "package x;\nclass P {}"), "S.java": ("java", "package y;\npublic class S { public void save(){} }"),
    })
    assert {("call", "A.java:A.m", "S.java:S.save"), ("call", "A.java:A.m", "A.java:A.n"),
            ("inherit", "A.java:A", "P.java:P"), ("import", "A.java", "S.java")} <= edges


def test_unknown_receiver_is_marked_as_a_guess():
    parsed = {"a.py": ("python", parse("class A:\n    def recalculate(self): pass\ndef f(x):\n    x.recalculate()\n    x.append(1)\n", "python"))}
    calls = [e for e in GraphBuilder(parsed).build() if e.kind == "call"]
    assert len(calls) == 1 and not calls[0].exact


def test_complexity_and_docs():
    f = parse('def f(a):\n    """Doc."""\n    if a and a > 1:\n        for x in a: pass\n', "python").symbols[0]
    assert (f.complexity, f.doc, f.start, f.end) == (4, "Doc.", 1, 4)


@pytest.mark.parametrize("language,source", [
    ("python", "import os\n\n\nclass Big:\n    x = 1\n\n" + "".join(f"    def m{i}(self):\n        value_{i} = compute(self, {i})\n        return value_{i}\n\n" for i in range(60))),
    ("python", "def huge():\n" + "".join(f"    step_{i} = transform(step, {i})\n" for i in range(200))),
    ("docs", "".join(f"## Section {i}\n\nSome words about topic {i}.\n\n" for i in range(150))),
])
def test_chunks_cover_the_file_with_exact_lines(language, source):
    lines, covered = source.split("\n"), set()
    for piece in chunk_file(source, language, parse(source, language)):
        assert piece.content == "\n".join(lines[piece.start - 1 : piece.end])
        assert len(piece.content) <= MAX_CHARS
        assert not covered & set(range(piece.start, piece.end + 1))
        covered |= set(range(piece.start, piece.end + 1))
    missed = [l for i, l in enumerate(lines, 1) if i not in covered and len(l.strip()) > 12]
    assert not missed


def test_comments_stay_with_their_function():
    source = "var a = require('a-module-name');\n\n/**\n * Send JSON.\n */\n\nres.json = function (body) { return this.send(body); };\n"
    pieces = chunk_file(source, "javascript", parse(source, "javascript"))
    assert [(p.start, p.end, p.symbol) for p in pieces] == [(1, 2, None), (3, 7, 0)]


def test_expand_identifiers():
    assert expand_identifiers("getUserName HTTPServer parse_url_path") == "get http name parse path server url user"


def test_collect_files_filters(tmp_path):
    for name, body in {"a.py": "x=1", "node_modules/b.js": "1", "c.png": "x", "d.min.js": "x", "package-lock.json": "{}", "win.py": "a\r\nb"}.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_bytes(body.encode())
    files, skipped = collect_files(tmp_path)
    assert {f[0]: f[2] for f in files} == {"a.py": "x=1", "win.py": "a\nb"}
    assert skipped["generated"] == 1


def test_cycles():
    assert [set(g) for g in cycles({1: {2}, 2: {3}, 3: {1}, 4: {1}, 5: set()})] == [{1, 2, 3}]


def test_citations():
    text = "Uses X [1][3], also [2, 9]. `items[4]` and [5](http://x)\n```\na[6]\n```"
    assert check_citations(text, 4) == {"cited": [1, 2, 3], "invalid": [9]}
