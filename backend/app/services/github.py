"""Fetching public GitHub repositories and choosing which files to index."""
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

from app.config import CLONE_TIMEOUT, MAX_FILE_BYTES, MAX_FILES

_URL = re.compile(
    r"^(?:(?:https?://)?(?:www\.)?github\.com/)?"
    r"(?P<owner>[A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/(?P<name>[A-Za-z0-9._-]{1,100}?)"
    r"(?:\.git)?(?:/(?:tree|blob)/.*)?/?(?:[?#].*)?$"
)

LANGUAGES = {
    ".py": "python",
    ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".mts": "typescript", ".cts": "typescript", ".tsx": "tsx",
    ".java": "java",
}
TEXT_LANGUAGES = {
    ".md": "docs", ".rst": "docs",
    ".toml": "config", ".yml": "config", ".yaml": "config", ".json": "config",
    ".ini": "config", ".cfg": "config", ".properties": "config", ".sql": "config",
}
TEXT_NAMES = {"Dockerfile": "config", "Makefile": "config", "requirements.txt": "config"}
SKIP_DIRS = {
    ".git", "node_modules", "bower_components", "vendor", "third_party", "dist", "build", "out",
    "target", "coverage", "venv", ".venv", "env", "__pycache__", ".next", ".nuxt", ".idea",
    ".vscode", "site-packages", "__snapshots__", ".yarn",
}
SKIP_NAMES = {"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "composer.lock"}
MAX_CONFIG_BYTES = 40_000


class RepoError(Exception):
    """A problem worth showing to the user as is."""


def parse_url(url: str) -> tuple[str, str]:
    match = _URL.match(url.strip())
    if not match or match["name"] in {".", ".."}:
        raise RepoError("Enter a GitHub repository address, such as https://github.com/pallets/flask")
    return match["owner"], match["name"]


def _git(args: list[str], cwd: Path | None = None) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1", "GCM_INTERACTIVE": "never"}
    try:
        result = subprocess.run(
            ["git", "-c", "credential.helper=", "-c", "core.symlinks=false", "-c", "core.longpaths=true", *args],
            cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=CLONE_TIMEOUT, stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        raise RepoError("Git is not installed on the server.") from None
    except subprocess.TimeoutExpired:
        raise RepoError(f"Downloading took longer than {CLONE_TIMEOUT} seconds, so it was stopped.") from None
    if result.returncode:
        message = result.stderr.strip()
        if re.search(r"not found|could not read Username|Authentication failed", message):
            raise RepoError("GitHub has no public repository at that address. Private repositories aren't supported.")
        raise RepoError("Git could not download the repository: " + (message.splitlines() or ["unknown error"])[-1])
    return result.stdout.strip()


def clone(owner: str, name: str, dest: Path) -> tuple[str, str]:
    """Shallow clone. Returns (branch, commit sha)."""
    _git(["clone", "--depth", "1", "--single-branch", "--no-tags",
          f"https://github.com/{owner}/{name}.git", str(dest)])
    return _git(["rev-parse", "--abbrev-ref", "HEAD"], dest), _git(["rev-parse", "HEAD"], dest)


def remove_tree(path: Path) -> None:
    def make_writable(func, p, _exc):  # git marks its object files read-only on Windows
        os.chmod(p, stat.S_IWRITE)
        func(p)

    shutil.rmtree(path, onexc=make_writable)


def language_of(path: Path) -> str | None:
    suffix = path.suffix.lower()
    return LANGUAGES.get(suffix) or TEXT_NAMES.get(path.name) or TEXT_LANGUAGES.get(suffix)


def _looks_generated(path: Path, text: str) -> bool:
    if re.search(r"\.min\.[cm]?js$|[.-]bundle\.js$", path.name):
        return True
    lines = text.count("\n") + 1
    return len(text) > 5000 and len(text) / lines > 300


def collect_files(root: Path) -> tuple[list[tuple[str, str, str]], dict]:
    """Returns ([(relative path, language, text)], counts of what was left out)."""
    found, skipped = [], {"too_large": 0, "generated": 0, "over_limit": 0}
    for folder, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.endswith(".egg-info"))
        for name in sorted(names):
            path = Path(folder) / name
            language = language_of(path)
            if not language or name in SKIP_NAMES or path.is_symlink():
                continue
            size = path.stat().st_size
            if size == 0:
                # Empty __init__.py files still mark packages.
                if name != "__init__.py":
                    continue
            if size > (MAX_CONFIG_BYTES if language == "config" else MAX_FILE_BYTES):
                skipped["too_large"] += 1
                continue
            text = path.read_bytes().decode("utf-8-sig", errors="replace").replace("\x00", "")
            text = text.replace("\r\n", "\n").replace("\r", "\n")
            if _looks_generated(path, text):
                skipped["generated"] += 1
                continue
            found.append((path.relative_to(root).as_posix(), language, text))
    # Under the limit, code takes priority over docs and config.
    found.sort(key=lambda f: f[1] in {"docs", "config"})
    skipped["over_limit"] = max(0, len(found) - MAX_FILES)
    return found[:MAX_FILES], skipped
