import ast
from datetime import date
import functools
import json
import os
from pathlib import Path
import re
import stat
import string
import sys
from urllib.parse import urlsplit


SLUG_RE = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
WEEK_RE = re.compile(r"^\d{4}-W\d{2}$")
URL_RE = re.compile(r"https?://[^\s<>\"')\]`]+", re.IGNORECASE)
MAX_READ_BYTES = 1024 * 1024
EMAIL_LOCAL_RE = re.compile(r"[A-Za-z0-9._%+-]")
EMAIL_DOMAIN_RE = re.compile(r"[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
JURISDICTIONS = {"US", "EU", "UK", "CN", "multi"}
ADVICE_CLASSES = {"none", "legal", "medical", "financial"}
CATEGORIES = {
    "ip",
    "contracts",
    "corporate",
    "employment",
    "litigation",
    "compliance",
    "trade",
    "immigration",
    "privacy",
    "general",
}
ADVICE_LINE = (
    "This skill is a general software tool. It is not legal, medical or "
    "financial advice and does not replace a licensed professional."
)
SOURCE_HEADER = "| Source | URL | Date read | Used for |"
SOURCE_SEPARATOR = "|---|---|---|---|"
ROOT_FILES = {
    ".claude-plugin/marketplace.json",
    ".claude-plugin/plugin.json",
    ".cursor/rules/attribution.mdc",
    ".gitattributes",
    ".github/copilot-instructions.md",
    ".gitignore",
    "AGENTS.md",
    "CITATION.cff",
    "CLAUDE.md",
    "LICENSE",
    "NOTICE",
    "README.md",
    "SECURITY.md",
    "catalog.json",
    "scripts/check_skills.py",
    "scripts/test_check_skills.py",
    "skills/.gitkeep",
    "templates/BUILD_CARD.template.md",
    "templates/CATALOG_ENTRY.md",
    "templates/SKILL.template.md",
    "templates/SOURCES.template.md",
}
CATALOG_FIELDS = {
    "slug",
    "name",
    "summary",
    "category",
    "jurisdiction",
    "added",
    "week",
    "version",
    "has_scripts",
    "advice_class",
    "published",
    "repo_path",
}
PLUGIN_FIELDS = {
    "name",
    "displayName",
    "version",
    "description",
    "author",
    "homepage",
    "repository",
    "license",
    "keywords",
}
MARKETPLACE_FIELDS = {"name", "owner", "metadata", "plugins"}
MARKETPLACE_PLUGIN_FIELDS = {
    "name",
    "source",
    "description",
    "version",
    "license",
    "homepage",
    "keywords",
}
NETWORK_MODULES = {
    "socket",
    "ssl",
    "http",
    "urllib",
    "ftplib",
    "smtplib",
    "poplib",
    "imaplib",
    "telnetlib",
    "xmlrpc",
    "socketserver",
    "asyncio",
    "webbrowser",
}


def safe(value):
    rendered = ascii(str(value))
    return rendered[1:-1] if rendered[:1] in {"'", '"'} else rendered


def relative(path, root):
    try:
        value = path.relative_to(root).as_posix()
    except ValueError:
        value = str(path)
    return safe(value or ".")


def finding(rule, path, root, message):
    return (rule, relative(path, root), safe(message))


def real_date(value):
    if not isinstance(value, str) or not DATE_RE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def valid_slug(value):
    return isinstance(value, str) and 3 <= len(value) <= 48 and bool(
        SLUG_RE.fullmatch(value)
    )


def find_urls(text):
    return [url.rstrip(".,;:!?") for url in URL_RE.findall(text)]


def split_url(url):
    try:
        return urlsplit(url)
    except ValueError:
        return None


def url_host(url):
    parsed = split_url(url)
    if parsed is None:
        return ""
    try:
        host = parsed.hostname
    except ValueError:
        host = None
    return (host or "").rstrip(".").lower()


def is_reparse_or_link(path):
    try:
        if os.path.islink(path):
            return True
        isjunction = getattr(os.path, "isjunction", None)
        if isjunction is not None and isjunction(path):
            return True
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) in (
        0xA000000C,
        0xA0000003,
    )


def resolved_inside(path, root):
    try:
        return Path(os.path.realpath(path)).is_relative_to(Path(os.path.realpath(root)))
    except (OSError, ValueError):
        return False


def link_in_path(path, root):
    try:
        parts = Path(path).relative_to(root).parts
    except ValueError:
        return True
    current = Path(root)
    for part in parts:
        current = current / part
        if is_reparse_or_link(current):
            return True
    return False


def regular_file(path):
    return path.is_file() and not is_reparse_or_link(path)


def read_text(path, root, findings, seen_decode=None):
    if link_in_path(path, root) or not resolved_inside(path, root):
        return None
    try:
        info = os.lstat(path)
    except OSError as error:
        findings.append(finding("R3", path, root, f"cannot read file: {error}"))
        return None
    if stat.S_ISLNK(info.st_mode):
        return None
    if not stat.S_ISREG(info.st_mode):
        findings.append(finding("R3", path, root, "not a regular file"))
        return None
    if info.st_size > MAX_READ_BYTES:
        findings.append(finding("R3", path, root, "file is too large to check"))
        return None
    try:
        return path.read_text(encoding="utf-8", errors="strict")
    except UnicodeDecodeError as error:
        marker = str(path)
        if seen_decode is None or marker not in seen_decode:
            findings.append(finding("R3", path, root, f"invalid UTF-8: {error}"))
            if seen_decode is not None:
                seen_decode.add(marker)
        return None
    except OSError as error:
        findings.append(finding("R3", path, root, f"cannot read file: {error}"))
        return None


def ignored_parts(path, root):
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return False
    return bool(parts) and (parts[0] == ".git" or "__pycache__" in parts)


def root_files(root):
    files = []
    for current, directories, names in os.walk(root, followlinks=False):
        current_path = Path(current)
        skipped = {"__pycache__"}
        if current_path == Path(root):
            skipped.add(".git")
        directories[:] = [
            name
            for name in directories
            if name not in skipped and not is_reparse_or_link(current_path / name)
        ]
        for name in names:
            path = current_path / name
            if is_reparse_or_link(path):
                continue
            if not ignored_parts(path, root):
                files.append(path)
    return files


def skill_directories(root):
    skills = root / "skills"
    if not skills.is_dir() or is_reparse_or_link(skills) or not resolved_inside(skills, root):
        return []
    return sorted(
        path
        for path in skills.iterdir()
        if path.is_dir()
        and not is_reparse_or_link(path)
        and resolved_inside(path, root)
        and path.name != "__pycache__"
    )


def parse_front_matter(text, path, root):
    findings = []
    values = {}
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        return values, "", [finding("R1", path, root, "line 1 must be ---")]
    try:
        end = lines.index("---", 1)
    except ValueError:
        return values, "", [finding("R1", path, root, "front matter is not closed")]
    in_metadata = False
    for line_number, line in enumerate(lines[1:end], 2):
        key = None
        value = None
        if line == "metadata:":
            if "metadata" in values:
                findings.append(
                    finding("R1", path, root, f"duplicate metadata at line {line_number}")
                )
            values["metadata"] = ""
            in_metadata = True
            continue
        if line.startswith("  "):
            match = re.fullmatch(r"  ([A-Za-z0-9_-]+): (.*)", line)
            if in_metadata and match:
                key = "metadata." + match.group(1)
                value = match.group(2)
        else:
            in_metadata = False
            match = re.fullmatch(r"([A-Za-z0-9_-]+): (.*)", line)
            if match:
                key = match.group(1)
                value = match.group(2)
        if key is None:
            findings.append(
                finding("R1", path, root, f"invalid front matter line {line_number}")
            )
            continue
        if key in values:
            findings.append(
                finding("R1", path, root, f"duplicate key {key} at line {line_number}")
            )
        else:
            values[key] = value
        if value.startswith(("'", '"')):
            findings.append(
                finding("R1", path, root, f"quoted value for {key} at line {line_number}")
            )
    body = "\n".join(lines[end + 1 :])
    return values, body, findings


def check_r1(skill, root, text):
    path = skill / "SKILL.md"
    values, body, findings = parse_front_matter(text, path, root)
    required = {
        "name",
        "description",
        "license",
        "metadata.version",
        "metadata.added",
        "metadata.jurisdiction",
        "metadata.advice_class",
    }
    allowed = required | {"allowed-tools", "metadata"}
    advice = values.get("metadata.advice_class")
    review_keys = {
        "metadata.last-primary-source-review",
        "metadata.revalidate-by",
    }
    if advice != "none":
        required |= review_keys
        allowed |= review_keys
    for key in sorted(required - values.keys()):
        findings.append(finding("R1", path, root, f"missing key {key}"))
    for key in sorted(values.keys() - allowed):
        findings.append(finding("R1", path, root, f"unexpected key {key}"))
    name = values.get("name")
    if name != skill.name or not valid_slug(name):
        findings.append(finding("R1", path, root, "name must match the valid folder slug"))
    if values.get("license") != "Apache-2.0":
        findings.append(finding("R1", path, root, "license must be Apache-2.0"))
    if not VERSION_RE.fullmatch(values.get("metadata.version", "")):
        findings.append(finding("R1", path, root, "version is invalid"))
    if real_date(values.get("metadata.added")) is None:
        findings.append(finding("R1", path, root, "added date is invalid"))
    if values.get("metadata.jurisdiction") not in JURISDICTIONS:
        findings.append(finding("R1", path, root, "jurisdiction is invalid"))
    if advice not in ADVICE_CLASSES:
        findings.append(finding("R1", path, root, "advice class is invalid"))
    description = values.get("description", "")
    if not 40 <= len(description) <= 400:
        findings.append(finding("R1", path, root, "description length is invalid"))
    if "Use when" not in description or description.startswith("<"):
        findings.append(finding("R1", path, root, "description format is invalid"))
    if advice == "none" and values.keys() & review_keys:
        findings.append(finding("R1", path, root, "review dates are not allowed"))
    if advice in ADVICE_CLASSES - {"none"}:
        reviewed = real_date(values.get("metadata.last-primary-source-review"))
        revalidate = real_date(values.get("metadata.revalidate-by"))
        if reviewed is None or revalidate is None:
            findings.append(finding("R1", path, root, "review dates are invalid"))
        elif not 1 <= (revalidate - reviewed).days <= 90:
            findings.append(finding("R1", path, root, "revalidation interval is invalid"))
    return findings, values, body


def script_paths(skill):
    scripts = skill / "scripts"
    if not scripts.is_dir() or is_reparse_or_link(scripts):
        return []
    return sorted(
        path
        for path in scripts.iterdir()
        if regular_file(path) and path.suffix in {".py", ".sh"}
    )


@functools.lru_cache(maxsize=64)
def parse_python(text):
    """Parse once per distinct text: (tree, None) or (None, error)."""
    try:
        return ast.parse(text), None
    except (RecursionError, MemoryError) as error:
        return None, error
    except (SyntaxError, ValueError) as error:
        return None, error


def python_tree(text):
    return parse_python(text)[0]


def script_uses_network(path, text):
    if URL_RE.search(text):
        return True
    if path.suffix == ".sh":
        return bool(
            re.search(r"\b(curl|wget|nc|ncat|ssh|scp|rsync|ftp)\b", text)
            or "/dev/tcp/" in text
        )
    tree = python_tree(text)
    if tree is not None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                if any(alias.name.split(".")[0] in NETWORK_MODULES for alias in node.names):
                    return True
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module.split(".")[0] in NETWORK_MODULES:
                    return True
    pattern = re.compile(
        r"[ \t]*(?:from|import)\s+(?:"
        + "|".join(sorted(NETWORK_MODULES))
        + r")(?:\.|\s|$)"
    )
    return any(pattern.match(line) for line in text.splitlines())


def parse_sources(skill, root, findings, seen_decode):
    path = skill / "SOURCES.md"
    result = {"hosts": set(), "service_hosts": set(), "rows": []}
    if not regular_file(path):
        return result
    text = read_text(path, root, findings, seen_decode)
    if text is None:
        return result
    lines = text.splitlines()
    if len(lines) < 2 or lines[0] != SOURCE_HEADER:
        findings.append(finding("R3", path, root, "invalid source header"))
    if len(lines) < 2 or lines[1] != SOURCE_SEPARATOR:
        findings.append(finding("R3", path, root, "invalid source separator"))
    for number, line in enumerate(lines[2:], 3):
        if not line:
            continue
        cells = [cell.strip() for cell in line.split("|")[1:-1]] if line.startswith("|") and line.endswith("|") else []
        if len(cells) != 4:
            findings.append(finding("R3", path, root, f"invalid source row {number}"))
            continue
        source, url, read_on, used_for = cells
        parsed = split_url(url)
        if (
            not source
            or not re.fullmatch(r"https://\S+", url)
            or parsed is None
            or parsed.scheme != "https"
            or not parsed.hostname
        ):
            findings.append(finding("R3", path, root, f"invalid source URL at row {number}"))
        if real_date(read_on) is None:
            findings.append(finding("R3", path, root, f"invalid source date at row {number}"))
        if not used_for.startswith(("primary source:", "service:")):
            findings.append(finding("R3", path, root, f"invalid use at row {number}"))
        host = url_host(url)
        if host:
            result["hosts"].add(host)
            if used_for.startswith("service:"):
                result["service_hosts"].add(host)
        result["rows"].append((source, url, read_on, used_for))
    return result


def check_r3(skill, root, values, skill_text, scripts, sources, findings, seen_decode):
    if not valid_slug(skill.name):
        findings.append(finding("R3", skill, root, "invalid skill folder name"))
    required = {
        "SKILL.md",
        "examples/input.md",
        "examples/expected-shape.md",
    }
    present = set()
    for current, directories, names in os.walk(skill, followlinks=False):
        current_path = Path(current)
        directories[:] = [
            name
            for name in directories
            if name != "__pycache__" and not is_reparse_or_link(current_path / name)
        ]
        for name in names:
            path = current_path / name
            if is_reparse_or_link(path):
                continue
            relative_name = path.relative_to(skill).as_posix()
            present.add(relative_name)
            allowed = relative_name in required | {"SOURCES.md"} or (
                len(path.relative_to(skill).parts) == 2
                and path.relative_to(skill).parts[0] == "scripts"
                and path.suffix in {".py", ".sh"}
            )
            if not allowed:
                findings.append(finding("R3", path, root, "file is not allowed"))
            try:
                too_large = path.stat().st_size >= 200 * 1024
            except OSError as error:
                too_large = True
                findings.append(finding("R3", path, root, f"cannot stat file: {error}"))
            else:
                if too_large:
                    findings.append(finding("R3", path, root, "file is not under 200 KB"))
            if not too_large:
                read_text(path, root, findings, seen_decode)
        for name in directories:
            path = current_path / name
            relative_parts = path.relative_to(skill).parts
            allowed_directory = relative_parts in {("examples",), ("scripts",)}
            if not allowed_directory:
                findings.append(finding("R3", path, root, "directory is not allowed"))
    for name in sorted(required - present):
        findings.append(finding("R3", skill / name, root, "required file is missing"))
    for name in ("examples/input.md", "examples/expected-shape.md"):
        path = skill / name
        if regular_file(path):
            text = read_text(path, root, findings, seen_decode)
            if text is not None and not text.strip():
                findings.append(finding("R3", path, root, "example file is empty"))
    if skill_text is not None and len(skill_text.splitlines()) > 400:
        findings.append(finding("R3", skill / "SKILL.md", root, "SKILL.md exceeds 400 lines"))
    network = any(script_uses_network(path, text) for path, text in scripts)
    non_allowlisted_url = any(not url_allowed(url) for url in find_urls(skill_text or ""))
    sources_required = values.get("metadata.advice_class") != "none" or network or non_allowlisted_url
    if sources_required and not regular_file(skill / "SOURCES.md"):
        findings.append(finding("R3", skill / "SOURCES.md", root, "SOURCES.md is required"))
    return network


def check_symlinks(root):
    findings = []
    for current, directories, names in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name in directories + names:
            path = current_path / name
            if is_reparse_or_link(path):
                findings.append(finding("R3", path, root, "symlink is not allowed"))
        directories[:] = [
            name for name in directories if not is_reparse_or_link(current_path / name)
        ]
    return findings


def check_r2(root, findings, seen_decode):
    blocked = [
        "work" + "buddy",
        "ten" + "cent",
        "skill" + "hub",
        "code" + "buddy",
        "q" + "claw",
        "\u817e\u8baf",
    ]
    excluded = {"scripts/check_skills.py", "scripts/test_check_skills.py"}
    result = []
    for path in root_files(root):
        if path.relative_to(root).as_posix() in excluded:
            continue
        try:
            text = read_text(path, root, findings, seen_decode)
            if text is None:
                continue
            lowered = text.casefold()
            for word in blocked:
                if word.casefold() in lowered:
                    result.append(finding("R2", path, root, "blocked word found"))
        except Exception as error:
            result.append(error_finding("R2", path, root, error))
    return result


def optional_secret(name, skill_text):
    pattern = r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])"
    for paragraph in re.split(r"(?:\r?\n){2,}", skill_text):
        if re.search(pattern, paragraph) and "optional" in paragraph.lower():
            return True
    return False


ENV_CALLS = {"os.getenv", "os.environ.get", "os.environ.pop", "os.environ.setdefault"}


def attribute_chain(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return list(reversed(parts))
    return None


class CannotCheck(Exception):
    pass


OS_ALIASES = {"posix", "nt"}


def resolve(node, imports):
    chain = attribute_chain(node)
    if not chain:
        return []
    bases = imports.get(chain[0], {chain[0]})
    result = []
    for base in sorted(bases):
        parts = base.split(".")
        if parts[0] in OS_ALIASES:
            parts[0] = "os"
        result.append(".".join(parts + chain[1:]))
    return result


def build_imports(tree):
    """Map each bound name to the dotted names it may stand for, in one worklist pass."""
    imports = {}
    assigns = []
    dependents = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    imports.setdefault(alias.asname, set()).add(alias.name)
                else:
                    top = alias.name.split(".")[0]
                    imports.setdefault(top, set()).add(top)
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                if alias.name != "*":
                    imports.setdefault(alias.asname or alias.name, set()).add(
                        f"{node.module}.{alias.name}"
                    )
        elif isinstance(node, ast.Assign) and isinstance(node.value, (ast.Name, ast.Attribute)):
            chain = attribute_chain(node.value)
            if chain:
                assigns.append(node)
                dependents.setdefault(chain[0], []).append(node)
    queue = list(assigns)
    queued = {id(node) for node in queue}
    steps = 0
    limit = 40 * (len(assigns) + 10)
    while queue:
        node = queue.pop()
        queued.discard(id(node))
        steps += 1
        if steps > limit:
            raise CannotCheck("alias chain is too long")
        chain = attribute_chain(node.value)
        if chain[0] not in imports:
            continue
        values = resolve(node.value, imports)
        for target in node.targets:
            if not isinstance(target, ast.Name):
                continue
            bound = imports.setdefault(target.id, set())
            grown = False
            for value in values:
                if value not in bound:
                    bound.add(value)
                    grown = True
            if len(bound) > 64:
                raise CannotCheck("alias chain is too long")
            if grown:
                for other in dependents.get(target.id, ()):
                    if id(other) not in queued:
                        queued.add(id(other))
                        queue.append(other)
    return imports


def python_secret_names(text):
    names = set()
    tree = python_tree(text)
    if tree is None:
        return names
    try:
        imports = build_imports(tree)
    except CannotCheck:
        return names
    for node in ast.walk(tree):
        key = None
        if isinstance(node, ast.Call) and node.args:
            if any(value in ENV_CALLS for value in resolve(node.func, imports)):
                key = node.args[0]
        elif isinstance(node, ast.Subscript):
            if any(value == "os.environ" for value in resolve(node.value, imports)):
                key = node.slice
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            names.add(key.value)
    return names


def check_r4(skill, root, skill_text, scripts, include_skill=True):
    findings = []
    paid = [
        "api key required",
        "requires a paid",
        "requires an api key",
        "sign up for a paid",
    ]
    skill_pair = [(skill / "SKILL.md", skill_text)] if include_skill else []
    for path, text in skill_pair + scripts:
        lowered = text.lower()
        for phrase in paid:
            if phrase in lowered:
                findings.append(finding("R4", path, root, "paid access is required"))
    for path, text in scripts:
        secret_names = set()
        if path.suffix == ".py":
            patterns = [
                r"os\.environ\s*\[\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]\s*\]",
                r"os\.environ\.get\s*\(\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]",
                r"os\.getenv\s*\(\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]",
            ]
            secret_names.update(python_secret_names(text))
        else:
            patterns = [r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?"]
        for pattern in patterns:
            secret_names.update(re.findall(pattern, text))
        for name in sorted(secret_names):
            if re.search(r"(KEY|SECRET|TOKEN|PASSWORD|PAT)$", name) and not optional_secret(
                name, skill_text
            ):
                findings.append(finding("R4", path, root, f"credential variable {name}"))
    return findings


PY_MODULES = frozenset(
    {
        "argparse",
        "collections",
        "collections.abc",
        "csv",
        "dataclasses",
        "datetime",
        "decimal",
        "enum",
        "fractions",
        "functools",
        "itertools",
        "json",
        "math",
        "pathlib",
        "re",
        "statistics",
        "string",
        "sys",
        "textwrap",
        "typing",
        "unicodedata",
    }
)
# Spec S3 section 6.1: the names each allowed module may expose. Generated once
# with Python 3.14 (module.__all__, else the public dir() names; module objects
# and the deny set dropped; collections gains abc). Not computed at run time.
PY_MODULE_ATTRS = {
    "argparse": frozenset(
        (
            "Action ArgumentDefaultsHelpFormatter ArgumentError ArgumentParser ArgumentTypeError "
            "BooleanOptionalAction HelpFormatter MetavarTypeHelpFormatter Namespace ONE_OR_MORE "
            "OPTIONAL PARSER REMAINDER RawDescriptionHelpFormatter RawTextHelpFormatter SUPPRESS "
            "ZERO_OR_MORE "
        ).split()
    ),
    "collections": frozenset(
        (
            "ChainMap Counter OrderedDict UserDict UserList UserString abc defaultdict deque "
            "namedtuple "
        ).split()
    ),
    "collections.abc": frozenset(
        (
            "AsyncGenerator AsyncIterable AsyncIterator Awaitable Buffer ByteString Callable "
            "Collection Container Coroutine Generator Hashable ItemsView Iterable Iterator "
            "KeysView Mapping MappingView MutableMapping MutableSequence MutableSet Reversible "
            "Sequence Set Sized ValuesView "
        ).split()
    ),
    "csv": frozenset(
        (
            "Dialect DictReader DictWriter Error QUOTE_ALL QUOTE_MINIMAL QUOTE_NONE "
            "QUOTE_NONNUMERIC QUOTE_NOTNULL QUOTE_STRINGS Sniffer excel excel_tab "
            "field_size_limit get_dialect list_dialects reader register_dialect unix_dialect "
            "unregister_dialect writer "
        ).split()
    ),
    "dataclasses": frozenset(
        (
            "Field FrozenInstanceError InitVar KW_ONLY MISSING asdict astuple dataclass field "
            "fields is_dataclass replace "
        ).split()
    ),
    "datetime": frozenset(
        (
            "MAXYEAR MINYEAR UTC date datetime time timedelta timezone tzinfo "
        ).split()
    ),
    "decimal": frozenset(
        (
            "BasicContext Clamped Context ConversionSyntax Decimal DecimalException DecimalTuple "
            "DefaultContext DivisionByZero DivisionImpossible DivisionUndefined ExtendedContext "
            "FloatOperation HAVE_CONTEXTVAR HAVE_THREADS IEEEContext IEEE_CONTEXT_MAX_BITS "
            "Inexact InvalidContext InvalidOperation MAX_EMAX MAX_PREC MIN_EMIN MIN_ETINY "
            "Overflow ROUND_05UP ROUND_CEILING ROUND_DOWN ROUND_FLOOR ROUND_HALF_DOWN "
            "ROUND_HALF_EVEN ROUND_HALF_UP ROUND_UP Rounded Subnormal Underflow getcontext "
            "localcontext setcontext "
        ).split()
    ),
    "enum": frozenset(
        (
            "CONFORM CONTINUOUS EJECT Enum EnumCheck EnumDict Flag FlagBoundary "
            "IntEnum IntFlag KEEP NAMED_FLAGS ReprEnum STRICT StrEnum UNIQUE auto global_enum "
            "global_enum_repr global_flag_repr global_str member nonmember pickle_by_enum_name "
            "pickle_by_global_name property unique verify "
        ).split()
    ),
    "fractions": frozenset(
        (
            "Fraction "
        ).split()
    ),
    "functools": frozenset(
        (
            "Placeholder WRAPPER_ASSIGNMENTS WRAPPER_UPDATES cache cached_property cmp_to_key "
            "lru_cache partial partialmethod reduce total_ordering update_wrapper wraps "
        ).split()
    ),
    "itertools": frozenset(
        (
            "accumulate batched chain combinations combinations_with_replacement compress count "
            "cycle dropwhile filterfalse groupby islice pairwise permutations product repeat "
            "starmap takewhile tee zip_longest "
        ).split()
    ),
    "json": frozenset(
        (
            "JSONDecodeError JSONDecoder JSONEncoder dump dumps load loads "
        ).split()
    ),
    "math": frozenset(
        (
            "acos acosh asin asinh atan atan2 atanh cbrt ceil comb copysign cos cosh degrees dist "
            "e erf erfc exp exp2 expm1 fabs factorial floor fma fmod frexp fsum gamma gcd hypot "
            "inf isclose isfinite isinf isnan isqrt lcm ldexp lgamma log log10 log1p log2 modf "
            "nan nextafter perm pi pow prod radians remainder sin sinh sqrt sumprod tan tanh tau "
            "trunc ulp "
        ).split()
    ),
    "pathlib": frozenset(
        (
            "Path PosixPath PurePath PurePosixPath PureWindowsPath UnsupportedOperation "
            "WindowsPath "
        ).split()
    ),
    "re": frozenset(
        (
            "A ASCII DOTALL I IGNORECASE L LOCALE M MULTILINE Match NOFLAG Pattern PatternError "
            "RegexFlag S U UNICODE VERBOSE X compile error escape findall finditer fullmatch "
            "match purge search split sub subn "
        ).split()
    ),
    "statistics": frozenset(
        (
            "NormalDist StatisticsError correlation covariance fmean geometric_mean harmonic_mean "
            "kde kde_random linear_regression mean median median_grouped median_high median_low "
            "mode multimode pstdev pvariance quantiles stdev variance "
        ).split()
    ),
    "string": frozenset(
        (
            "Template ascii_letters ascii_lowercase ascii_uppercase capwords digits hexdigits "
            "octdigits printable punctuation whitespace "
        ).split()
    ),
    "textwrap": frozenset(
        (
            "TextWrapper dedent fill indent shorten wrap "
        ).split()
    ),
    "typing": frozenset(
        (
            "AbstractSet Annotated Any AnyStr AsyncContextManager AsyncGenerator AsyncIterable "
            "AsyncIterator Awaitable BinaryIO ByteString Callable ChainMap ClassVar Collection "
            "Concatenate Container ContextManager Coroutine Counter DefaultDict Deque Dict Final "
            "FrozenSet Generator Generic Hashable IO ItemsView Iterable Iterator KeysView List "
            "Literal LiteralString Mapping MappingView Match MutableMapping MutableSequence "
            "MutableSet NamedTuple Never NewType NoDefault NoReturn NotRequired Optional "
            "OrderedDict ParamSpec ParamSpecArgs ParamSpecKwargs Pattern Protocol ReadOnly "
            "Required Reversible Self Sequence Set Sized SupportsAbs SupportsBytes "
            "SupportsComplex SupportsFloat SupportsIndex SupportsInt SupportsRound TYPE_CHECKING "
            "Text TextIO Tuple Type TypeAlias TypeAliasType TypeGuard TypeIs TypeVar TypeVarTuple "
            "TypedDict Union Unpack ValuesView assert_never assert_type cast clear_overloads "
            "dataclass_transform final get_args get_origin get_overloads get_protocol_members "
            "is_protocol is_typeddict no_type_check no_type_check_decorator overload override "
            "reveal_type runtime_checkable "
        ).split()
    ),
    "unicodedata": frozenset(
        (
            "UCD bidirectional category combining decimal decomposition digit east_asian_width "
            "is_normalized lookup mirrored name normalize numeric ucd_3_2_0 unidata_version "
        ).split()
    ),
}
PY_BANNED = frozenset(
    (
        "eval exec compile __import__ globals locals vars setattr delattr breakpoint "
        "memoryview open_code exit quit help input system popen spawn fork kill environ "
        "getenv putenv modules meta_path path_hooks settrace setprofile unlink rmdir "
        "rmtree chmod lchmod chown symlink_to hardlink_to rename write_text write_bytes "
        "mkdir touch urlopen socket connect"
    ).split()
)
PY_BARE_ONLY = frozenset({"exit", "quit", "help", "input"})
PY_FRAME_NAMES = frozenset(
    (
        "gi_frame gi_code cr_frame ag_frame f_globals f_locals f_builtins f_back "
        "f_code tb_frame tb_next func_globals co_code co_consts"
    ).split()
)
PY_EXTRA_ATTR = frozenset(
    (
        "getattr hasattr parser evaluate format_map copy_into move move_into home "
        "expanduser fileno detach mro"
    ).split()
)
PY_BANNED_ATTR = (PY_BANNED - PY_BARE_ONLY - {"compile"}) | PY_FRAME_NAMES | PY_EXTRA_ATTR
# Attribute names with a call-shape rule: they may not be reached through getattr.
PY_SHAPE_ATTR = frozenset({"replace", "copy", "open", "format", "compile"})
PY_REPLACE_KEYWORDS = frozenset(
    "year month day hour minute second microsecond tzinfo fold".split()
)
PY_PATH_CLASSES = frozenset(
    "Path PurePath PosixPath WindowsPath PurePosixPath PureWindowsPath".split()
)
PY_PATH_PRIVATE = frozenset(
    (
        "_delete _copy_from _copy_from_file _copy_from_file_fallback "
        "_copy_from_symlink _read_args_from_files"
    ).split()
)
PY_BUILTIN_DECORATORS = frozenset({"property", "staticmethod", "classmethod"})
PY_DUNDER_NAMES = frozenset({"__name__", "__file__", "__doc__"})
PY_METHOD_DUNDERS = frozenset(
    (
        "__init__ __post_init__ __repr__ __str__ __eq__ __lt__ __hash__ __len__ "
        "__iter__ __next__ __enter__ __exit__ __contains__ __getitem__"
    ).split()
)
PY_SYS_OK = frozenset(
    {"argv", "exit", "stdin", "stdout", "stderr", "version_info", "maxsize"}
)
PY_MAX_LINES = 2000
PY_MAX_DEPTH = 200
PY_MAX_FINDINGS = 50


def is_dunder(name):
    return len(name) > 4 and name.startswith("__") and name.endswith("__")


@functools.lru_cache(maxsize=64)
def python_prepare(text):
    """Parse once and list the nodes iteratively: (nodes, parents, problem)."""
    lines = len(text.splitlines())
    if lines > PY_MAX_LINES:
        return None, None, f"Python script is too large to check ({lines} lines)"
    tree, error = parse_python(text)
    if isinstance(error, (RecursionError, MemoryError)):
        return None, None, "Python script is too large to check (nesting)"
    if error is not None:
        line = getattr(error, "lineno", None) or 0
        return None, None, f"Python script does not parse (syntax error at line {line})"
    nodes, parents, stack = [], {}, [(tree, 1)]
    while stack:
        node, depth = stack.pop()
        if depth > PY_MAX_DEPTH:
            line = getattr(node, "lineno", 0)
            return None, None, f"Python script is too large to check (nesting deeper than {PY_MAX_DEPTH} at line {line})"
        nodes.append(node)
        for child in ast.iter_child_nodes(node):
            parents[child] = node
            stack.append((child, depth + 1))
    return nodes, parents, None


def python_report(found):
    found.sort(key=lambda item: item[0])
    messages = [message for _, message in found[:PY_MAX_FINDINGS]]
    if len(found) > PY_MAX_FINDINGS:
        messages.append(f"{len(found) - PY_MAX_FINDINGS} further findings omitted")
    return messages


def sibling_exports(pool):
    """Spec S3 6.8: stem -> names a sibling module may hand to its importers.

    Only names bound at the top level by def, class, or an assignment whose value
    is not a bare name or an attribute of an imported name. Imports never export.
    """
    result = {}
    for path, text in pool:
        if path.suffix != ".py":
            continue
        tree, _ = parse_python(text)
        names = set()
        if tree is not None:
            imported = set()
            for stmt in tree.body:
                if isinstance(stmt, ast.Import):
                    for alias in stmt.names:
                        imported.add(alias.asname or alias.name.split(".")[0])
                elif isinstance(stmt, ast.ImportFrom):
                    for alias in stmt.names:
                        imported.add(alias.asname or alias.name)
            for stmt in tree.body:
                if isinstance(stmt, (ast.FunctionDef, ast.ClassDef)):
                    names.add(stmt.name)
                    continue
                if isinstance(stmt, ast.Assign):
                    targets, value = stmt.targets, stmt.value
                elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
                    targets, value = [stmt.target], stmt.value
                else:
                    continue
                if isinstance(value, ast.Name):
                    continue
                if isinstance(value, ast.Attribute):
                    chain = attribute_chain(value)
                    if chain is None or chain[0] in imported:
                        continue
                names.update(t.id for t in targets if isinstance(t, ast.Name))
            names = {n for n in names if n not in imported and not n.startswith("_")}
        result[path.stem] = frozenset(names)
    return result


def module_attr_sets(module, exports):
    sets = []
    if exports and module in exports:
        sets.append(exports[module])
    if module in PY_MODULE_ATTRS:
        sets.append(PY_MODULE_ATTRS[module])
    elif module == "sys":
        sets.append(PY_SYS_OK)
    return sets


def attr_allowed(module, name, exports):
    sets = module_attr_sets(module, exports)
    return bool(sets) and all(name in names for names in sets)


def format_fields_ok(text, depth=0):
    """True when no replacement field of a format string reaches into attributes or items."""
    if depth > 3:
        return False
    for _, field, spec, _ in string.Formatter().parse(text):
        if field is not None and ("." in field or "[" in field):
            return False
        if spec and not format_fields_ok(spec, depth + 1):
            return False
    return True


def python_r5_messages(nodes, parents, local_modules, exports=None):
    """R5, items 1 to 3 and 6.1: which modules a script may import, and what from them."""
    found = []

    def add(node, text):
        found.append((node.lineno, f"{text} at line {node.lineno}"))

    for node in nodes:
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if not isinstance(parents.get(node), ast.Module):
            add(node, "import statement outside module top level")
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in PY_MODULES and alias.name not in local_modules:
                    add(node, f"import of {alias.name} is not allowed")
            continue
        module = node.module
        if node.level == 0:
            if module == "__future__":
                for alias in node.names:
                    if alias.name != "annotations":
                        add(node, f"import of {alias.name} from __future__ is not allowed")
                continue
            if module not in PY_MODULES and module not in local_modules:
                add(node, f"import from {module} is not allowed")
        elif node.level > 1 or (module is not None and module not in local_modules):
            add(node, "relative import is not allowed")
        for alias in node.names:
            name = alias.name
            if name == "*":
                add(node, "from-import of * is not allowed")
            elif module is None:
                if node.level == 1 and name not in local_modules:
                    add(node, f"relative import of {name} is not allowed")
            elif module == "sys":
                continue
            elif name in PY_BANNED or name in PY_BANNED_ATTR or is_dunder(name):
                continue
            elif (module in PY_MODULES or module in local_modules) and not attr_allowed(
                module, name, exports
            ):
                add(node, f"attribute {name} of module {module} is not on the allowed list")
    return python_report(found)


def python_r6_messages(nodes, parents, local_modules=frozenset(), exports=None):
    """R6, items 4 to 13 and section 6: an allowlist of names, attributes and calls."""
    found = []

    def add(node, text):
        line = getattr(node, "lineno", 0)
        found.append((line, f"{text} at line {line}"))

    def unchecked(node, text):
        add(node, f"{text} cannot be checked statically")

    modules, from_names, from_origin, defined, import_bound = {}, {}, {}, set(), {}

    def bind(node, bound, target):
        previous = import_bound.get(bound)
        if previous is not None and previous != target:
            add(node, f"rebinding of imported name {bound}")
        import_bound[bound] = target

    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    modules[alias.asname] = alias.name
                    bind(node, alias.asname, alias.name)
                else:
                    top = alias.name.split(".")[0]
                    modules[top] = top
                    bind(node, top, top)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                bound = alias.asname or alias.name
                bind(node, bound, f"{node.level}:{node.module}:{alias.name}")
                if node.level and node.module is None:
                    modules[bound] = alias.name
                elif (node.module, alias.name) == ("collections", "abc"):
                    modules[bound] = "collections.abc"
                else:
                    from_names[bound] = node.module or ""
                    from_origin[bound] = (node.module or "", alias.name)
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            defined.add(node.name)

    def base_of(expression):
        while isinstance(expression, ast.Attribute):
            expression = expression.value
        return expression

    def is_string(node):
        return isinstance(node, ast.Constant) and isinstance(node.value, str)

    def module_name(expression):
        if isinstance(expression, ast.Name):
            return modules.get(expression.id)
        if (
            isinstance(expression, ast.Attribute)
            and expression.attr == "abc"
            and isinstance(expression.value, ast.Name)
            and modules.get(expression.value.id) == "collections"
        ):
            return "collections.abc"
        return None

    def is_pathlib_ref(expression):
        if isinstance(expression, ast.Name):
            return from_origin.get(expression.id, ("",))[0] == "pathlib"
        return isinstance(expression, ast.Attribute) and module_name(expression.value) == "pathlib"

    def is_path_class(expression):
        if isinstance(expression, ast.Name):
            origin = from_origin.get(expression.id)
            return (
                origin is not None
                and origin[0] == "pathlib"
                and origin[1] in PY_PATH_CLASSES
                and isinstance(expression.ctx, ast.Load)
            )
        return (
            isinstance(expression, ast.Attribute)
            and expression.attr in PY_PATH_CLASSES
            and module_name(expression.value) == "pathlib"
            and isinstance(expression.ctx, ast.Load)
        )

    def path_class_position_ok(node):
        parent = parents.get(node)
        if isinstance(parent, ast.Call) and parent.func is node:
            return True
        if isinstance(parent, ast.Attribute) and parent.value is node and parent.attr == "cwd":
            grand = parents.get(parent)
            return (
                isinstance(grand, ast.Call)
                and grand.func is parent
                and not grand.args
                and not grand.keywords
            )
        current = node
        while True:
            up = parents.get(current)
            if up is None:
                break
            if isinstance(up, ast.arg) and up.annotation is current:
                return True
            if isinstance(up, (ast.FunctionDef, ast.AsyncFunctionDef)) and up.returns is current:
                return True
            if isinstance(up, ast.AnnAssign) and up.annotation is current:
                return True
            if isinstance(up, (ast.stmt, ast.arguments, ast.Lambda)):
                break
            current = up
        container = parent if isinstance(parent, ast.Tuple) else node
        call = parents.get(container)
        return (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id == "isinstance"
            and len(call.args) >= 2
            and call.args[1] is container
        )

    def method_parameters(node):
        """Parameter names of the method that directly holds node, else None."""
        current = parents.get(node)
        while current is not None:
            if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                if not isinstance(current, ast.FunctionDef) or not isinstance(
                    parents.get(current), ast.ClassDef
                ):
                    return None
                a = current.args
                names = {x.arg for x in a.posonlyargs + a.args + a.kwonlyargs}
                names.update(x.arg for x in (a.vararg, a.kwarg) if x is not None)
                return names
            if isinstance(current, (ast.ClassDef, ast.Module)):
                return None
            current = parents.get(current)
        return None

    def check_open(node, position):
        if any(isinstance(arg, ast.Starred) for arg in node.args) or any(
            keyword.arg is None for keyword in node.keywords
        ):
            unchecked(node, "open() with unpacked arguments")
            return
        if position == 0 and len(node.args) > 1 and is_string(node.args[1]):
            add(node, "open() with a mode in the second positional argument")
            return
        if len(node.args) > position:
            mode = node.args[position]
        else:
            mode = next((k.value for k in node.keywords if k.arg == "mode"), None)
        if mode is None:
            return
        if not is_string(mode):
            unchecked(node, "open() with a non-literal mode")
        elif any(letter in mode.value for letter in "wax+"):
            add(node, "open() for writing")

    def replace_ok(call, func):
        if call is None or is_pathlib_ref(func.value):
            return False
        if any(isinstance(arg, ast.Starred) for arg in call.args) or any(
            keyword.arg is None for keyword in call.keywords
        ):
            return False
        if len(call.args) >= 2:
            return True
        return (
            not call.args
            and bool(call.keywords)
            and all(keyword.arg in PY_REPLACE_KEYWORDS for keyword in call.keywords)
        )

    def check_call(node):
        func = node.func
        if not (
            isinstance(func, ast.Name)
            or (
                isinstance(func, ast.Attribute)
                and isinstance(
                    base_of(func),
                    (
                        ast.Name, ast.Call, ast.Subscript, ast.Constant, ast.JoinedStr,
                        ast.List, ast.Tuple, ast.Set, ast.Dict,
                    ),
                )
            )
        ):
            unchecked(node, "call of this kind of expression")
        fname = func.id if isinstance(func, ast.Name) else None
        if fname in ("getattr", "hasattr"):
            args = node.args
            if len(args) < 2 or isinstance(args[0], ast.Starred) or not is_string(args[1]):
                unchecked(node, f"{fname} with a non-literal attribute name")
            else:
                value = args[1].value
                if value in PY_BANNED_ATTR or value == "compile":
                    add(node, f"banned name {value} in {fname}")
                elif is_dunder(value):
                    add(node, f"dunder name {value} in {fname}")
                elif value.startswith("_"):
                    add(node, f"private name {value} in {fname}")
                elif value in PY_SHAPE_ATTR:
                    unchecked(node, f"name {value} in {fname}")
            for extra in args[2:]:
                if is_string(extra) and is_dunder(extra.value):
                    add(node, f"dunder name {extra.value} in {fname}")
        elif fname == "super" and (node.args or node.keywords):
            add(node, "super() with arguments")
        if fname == "open":
            check_open(node, 1)
        elif isinstance(func, ast.Attribute) and func.attr == "open":
            check_open(node, 0)

    def check_decorator(decorator):
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        base = base_of(target)
        if not isinstance(base, ast.Name):
            unchecked(decorator, "decorator expression")
            return
        if isinstance(target, ast.Name) and target.id in PY_BUILTIN_DECORATORS:
            return
        source = modules.get(base.id) if isinstance(target, ast.Attribute) else from_names.get(base.id)
        if source not in ("functools", "dataclasses") and base.id not in defined:
            add(decorator, f"decorator {base.id} is not allowed")

    def check_attribute(node, parent):
        attr = node.attr
        real = module_name(node.value)
        call = parent if isinstance(parent, ast.Call) and parent.func is node else None
        if attr == "compile":
            if real != "re":
                add(node, f"banned attribute {attr}")
        elif attr in PY_BANNED_ATTR:
            add(node, f"banned attribute {attr}")
        elif is_dunder(attr):
            add(node, f"dunder attribute {attr}")
        elif attr.startswith("_"):
            params = method_parameters(node)
            ok = (
                attr not in PY_PATH_PRIVATE
                and params is not None
                and isinstance(node.value, ast.Name)
                and node.value.id in params
            )
            if not ok:
                add(node, f"private attribute {attr}")
        if attr == "replace" and real == "dataclasses":
            pass
        elif attr == "replace" and not replace_ok(call, node):
            add(node, "path replace is not allowed (only str.replace or datetime.replace call shapes)")
        elif attr == "copy" and not (
            call is not None
            and not call.args
            and not call.keywords
            and not is_pathlib_ref(node.value)
        ):
            add(node, "path copy is not allowed (only a call with no arguments)")
        elif attr == "open" and call is None:
            unchecked(node, "reference to .open")
        elif attr == "format":
            if call is None or not is_string(node.value):
                unchecked(node, ".format on this expression")
            else:
                try:
                    fine = format_fields_ok(node.value.value)
                except ValueError:
                    add(node, "format string does not parse")
                else:
                    if not fine:
                        add(node, "format field with attribute or index access is not allowed")
        if real is None:
            return
        if real == "sys":
            if attr not in PY_SYS_OK:
                add(node, f"sys.{attr} is not allowed")
        elif module_attr_sets(real, exports) and not attr_allowed(real, attr, exports):
            add(node, f"attribute {attr} of module {real} is not on the allowed list")
        if not isinstance(node.ctx, ast.Load):
            add(node, f"assignment to {real}.{attr}")
        if (real, attr) == ("collections", "abc") and not (
            isinstance(parent, ast.Attribute) and parent.value is node
        ):
            add(node, "module collections.abc used other than as an attribute base")

    bound_by = [ast.FunctionDef, ast.ClassDef, ast.ExceptHandler]
    for extra in ("MatchAs", "MatchStar", "TypeVar", "ParamSpec", "TypeVarTuple"):
        if hasattr(ast, extra):
            bound_by.append(getattr(ast, extra))
    bound_by = tuple(bound_by)

    for node in nodes:
        parent = parents.get(node)
        rebound = None
        if isinstance(node, bound_by):
            rebound = node.name
        elif isinstance(node, ast.arg):
            rebound = node.arg
        elif hasattr(ast, "MatchMapping") and isinstance(node, ast.MatchMapping):
            rebound = node.rest
        if rebound is not None and rebound in import_bound:
            add(node, f"rebinding of imported name {rebound}")
        if isinstance(node, ast.Name):
            name = node.id
            is_func = isinstance(parent, ast.Call) and parent.func is node
            if name in PY_BANNED and not (name == "compile" and from_names.get(name) == "re"):
                add(node, f"banned name {name}")
            elif is_dunder(name) and name not in PY_DUNDER_NAMES:
                add(node, f"dunder name {name}")
            if name == "type":
                add(node, "bare name type is not allowed, use isinstance")
            if name == "super" and not (is_func and not parent.args and not parent.keywords):
                add(node, "bare reference to super is not allowed")
            if name in ("getattr", "hasattr", "open") and not is_func:
                unchecked(node, f"reference to {name}")
            if name in import_bound and not isinstance(node.ctx, ast.Load):
                add(node, f"rebinding of imported name {name}")
            if name in modules and not (isinstance(parent, ast.Attribute) and parent.value is node):
                add(node, f"module {name} used other than as an attribute base")
            if is_path_class(node) and not path_class_position_ok(node):
                unchecked(node, "pathlib class used as a value")
        elif isinstance(node, ast.Attribute):
            check_attribute(node, parent)
            if is_path_class(node) and not path_class_position_ok(node):
                unchecked(node, "pathlib class used as a value")
        elif isinstance(node, ast.Call):
            check_call(node)
        elif isinstance(node, ast.keyword):
            if node.arg is None:
                value = node.value
                if isinstance(value, ast.Dict):
                    for key in value.keys:
                        if not is_string(key):
                            unchecked(node, "** of a dict with a key that is not a string literal")
                            break
                elif not isinstance(value, ast.Name):
                    unchecked(node, "** of this expression")
        elif isinstance(node, ast.Subscript):
            key = node.slice
            if is_string(key) and is_dunder(key.value) and key.value != "__main__":
                add(node, f"dunder key {key.value}")
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                banned = alias.name in PY_BANNED_ATTR or (
                    alias.name == "compile" and not (node.module == "re" and node.level == 0)
                )
                if banned or is_dunder(alias.name):
                    add(node, f"banned name {alias.name} imported")
                if node.module == "sys" and node.level == 0:
                    if alias.name != "*" and alias.name not in PY_SYS_OK:
                        add(node, f"sys.{alias.name} is not allowed")
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            if (
                isinstance(node, ast.FunctionDef)
                and is_dunder(node.name)
                and not (node.name in PY_METHOD_DUNDERS and isinstance(parent, ast.ClassDef))
            ):
                add(node, f"dunder definition {node.name}")
            if isinstance(node, ast.ClassDef) and any(k.arg == "metaclass" for k in node.keywords):
                add(node, "class with a metaclass keyword")
            for decorator in node.decorator_list:
                check_decorator(decorator)
        elif isinstance(node, ast.Delete):
            for target in node.targets:
                parts = target.elts if isinstance(target, (ast.Tuple, ast.List)) else [target]
                if not all(isinstance(part, (ast.Name, ast.Subscript)) for part in parts):
                    add(node, "del of something other than a name or subscript")
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            add(node, "global or nonlocal statement")
        elif isinstance(node, (ast.AsyncFunctionDef, ast.AsyncFor, ast.AsyncWith, ast.Await)):
            add(node, "async construct")
        elif isinstance(node, ast.comprehension) and node.is_async:
            add(node.target, "async comprehension")
    return python_report(found)


def check_r5(skill, root, scripts, all_scripts=None):
    findings = []
    pool = scripts if all_scripts is None else all_scripts
    local_modules = {path.stem for path, _ in pool if path.suffix == ".py"}
    exports = sibling_exports(pool)
    for path, text in scripts:
        if path.suffix != ".py":
            continue
        nodes, parents, problem = python_prepare(text)
        if problem is not None:
            continue
        for message in python_r5_messages(nodes, parents, local_modules, exports):
            findings.append(finding("R5", path, root, message))
    return findings


def markdown_table_row(line):
    stripped = line.strip()
    return stripped.startswith("|") and (
        stripped.endswith("|") or stripped.count("|") >= 2
    )


def pipes_to_shell(text, shells, markdown=False):
    joined = re.sub(r"\\\r?\n", " ", text)
    if markdown:
        joined = "\n".join(
            line for line in joined.splitlines() if not markdown_table_row(line)
        )
        joined = re.sub(r"\|[ \t]*(?:\r?\n[ \t]*)+", "| ", joined)
    else:
        joined = re.sub(r"\|(?:[ \t]*(?:#[^\r\n]*)?\r?\n[ \t]*)+", "| ", joined)
    pattern = re.compile(
        r"\s*(?:env\s+)?(?:/[\w./-]*/)?(?:" + shells + r")(?![\w-])"
    )
    for line in joined.splitlines():
        if "|" not in line:
            continue
        found = re.search(r"\b(?:curl|wget)\b", line)
        if not found:
            continue
        for segment in line[found.end() :].split("|")[1:]:
            if pattern.match(segment):
                return True
    return False


def shell_rm_dangerous(text):
    joined = re.sub(r"\\\r?\n", " ", text)
    for line in joined.splitlines():
        for found in re.finditer(r"(?<![\w-])rm(?=\s)", line):
            tokens = re.split(r"[;&|]", line[found.end() :], maxsplit=1)[0].split()
            recursive = forced = False
            targets = []
            for token in tokens:
                if token.startswith("--"):
                    recursive = recursive or token == "--recursive"
                    forced = forced or token == "--force"
                elif token.startswith("-") and len(token) > 1:
                    recursive = recursive or any(c in "rR" for c in token[1:])
                    forced = forced or "f" in token[1:]
                else:
                    targets.append(token.strip("\"'"))
            if recursive and forced and any(
                target.startswith(("/", "~", "$HOME", "${HOME}")) for target in targets
            ):
                return True
    return False


def check_r6(root, scripts, all_scripts=None):
    findings = []
    pool = scripts if all_scripts is None else all_scripts
    local_modules = frozenset(path.stem for path, _ in pool if path.suffix == ".py")
    exports = sibling_exports(pool)
    for path, text in scripts:
        if path.suffix == ".sh":
            if (
                re.search(r"(?<![\w-])(?:eval|sudo)(?=\s)", text)
                or shell_rm_dangerous(text)
                or pipes_to_shell(text.lower(), r"sh|bash|zsh|dash|ksh|python[0-9.]*")
            ):
                findings.append(finding("R6", path, root, "dangerous shell operation"))
            continue
        nodes, parents, problem = python_prepare(text)
        if problem is not None:
            findings.append(finding("R6", path, root, problem))
            continue
        for message in python_r6_messages(nodes, parents, local_modules, exports):
            findings.append(finding("R6", path, root, message))
    return findings


def url_allowed(url):
    parsed = split_url(url)
    if parsed is None:
        return False
    host = url_host(url)
    if host == "plaudeapi.com":
        return True
    repo = "/peterzhang12312/plaudeapi-agents"
    return (
        parsed.scheme.lower() == "https"
        and host == "github.com"
        and (parsed.path == repo or parsed.path.startswith(repo + "/"))
    )


PATH_BUILDERS = {
    "os.path.join",
    "posixpath.join",
    "ntpath.join",
    "pathlib.Path",
    "pathlib.PurePath",
    "pathlib.PosixPath",
    "pathlib.WindowsPath",
    "pathlib.PurePosixPath",
    "pathlib.PureWindowsPath",
}


def is_builder_call(node, imports):
    return isinstance(node, ast.Call) and any(
        name in PATH_BUILDERS for name in resolve(node.func, imports)
    )


def is_joinpath_call(node):
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "joinpath"
    )


def expanded_arguments(call):
    children = []
    for arg in call.args:
        if isinstance(arg, ast.Starred) and isinstance(arg.value, (ast.List, ast.Tuple)):
            children.extend(arg.value.elts)
        else:
            children.append(arg)
    return children


def path_components(node, imports):
    out = []
    stack = [("node", node)]
    while stack:
        kind, item = stack.pop()
        if kind == "end":
            if len(out) == item:
                out.append(None)
            continue
        if isinstance(item, ast.Constant) and isinstance(item.value, str):
            out.append(item.value)
        elif isinstance(item, ast.BinOp) and isinstance(item.op, ast.Div):
            stack.append(("node", item.right))
            stack.append(("node", item.left))
        elif is_builder_call(item, imports):
            stack.append(("end", len(out)))
            for child in reversed(expanded_arguments(item)):
                stack.append(("node", child))
        elif is_joinpath_call(item):
            for child in reversed(expanded_arguments(item)):
                stack.append(("node", child))
            stack.append(("node", item.func.value))
        else:
            out.append(None)
    return out


def division_leaves(node):
    leaves = []
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, ast.BinOp) and isinstance(item.op, ast.Div):
            stack.append(item.right)
            stack.append(item.left)
        else:
            leaves.append(item)
    return leaves


def joined_path_strings(text):
    tree = python_tree(text)
    if tree is None:
        return []
    try:
        imports = build_imports(tree)
    except CannotCheck:
        return []
    uses_pathlib = any(
        value.split(".")[0] == "pathlib" for values in imports.values() for value in values
    )
    parents = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent

    def pathlike(leaf):
        if is_builder_call(leaf, imports) or is_joinpath_call(leaf):
            return True
        if isinstance(leaf, ast.Call) and any(
            name.startswith("pathlib.") for name in resolve(leaf.func, imports)
        ):
            return True
        return uses_pathlib and not isinstance(leaf, ast.Constant)

    def inner(node):
        parent = parents.get(node)
        if isinstance(parent, ast.BinOp) and isinstance(parent.op, ast.Div):
            return True
        if isinstance(parent, ast.Call) and node in parent.args:
            if is_builder_call(parent, imports) or is_joinpath_call(parent):
                return True
        return (
            isinstance(parent, ast.Attribute)
            and parent.attr == "joinpath"
            and parent.value is node
        )

    result = []
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            if inner(node) or not any(pathlike(leaf) for leaf in division_leaves(node)):
                continue
        elif isinstance(node, ast.Call) and node.args:
            if not (is_builder_call(node, imports) or is_joinpath_call(node)) or inner(node):
                continue
        else:
            continue
        parts = path_components(node, imports)
        run = []
        start = 0
        for index, part in enumerate(parts + [None]):
            if part is not None:
                if not run:
                    start = index
                run.append(part.strip("/\\"))
                continue
            if run and (len(run) >= 2 or start > 0):
                for separator in ("/", "\\"):
                    result.append(separator + separator.join(run) + separator)
            run = []
    return result


def check_r7(skill, root, skill_text, scripts, sources, include_skill=True):
    findings = []
    sensitive = [
        ".ssh",
        "id_rsa",
        "id_ed25519",
        ".aws",
        ".netrc",
        ".git-credentials",
        ".gnupg",
        ".kube",
        ".docker/config.json",
        "gcloud",
        "logins.json",
        "key4.db",
        "User Data\\",
        "User Data/",
        "\\Login Data",
        "/Login Data",
        "\\Local State",
        "/Local State",
        "Library/Keychains",
        "/Cookies",
        "\\Cookies",
        "cookies.sqlite",
        "Credentials\\",
        "security find-generic-password",
        "cmdkey",
    ]
    skill_pair = [(skill / "SKILL.md", skill_text)] if include_skill else []
    for path, text in skill_pair + scripts:
        for url in find_urls(text):
            parsed = split_url(url)
            host = url_host(url)
            if not url_allowed(url) and host not in sources["hosts"]:
                findings.append(finding("R7", path, root, f"7a unlisted host {host}"))
            if parsed is not None and parsed.scheme.lower() == "http" and host not in {
                "localhost",
                "127.0.0.1",
            }:
                findings.append(finding("R7", path, root, f"7b insecure URL host {host}"))
        scanned = text
        if path.suffix == ".py":
            try:
                scanned = text + "\n" + "\n".join(joined_path_strings(text))
            except RecursionError:
                findings.append(
                    finding("R7", path, root, "path expressions cannot be checked statically")
                )
        if any(value in scanned for value in sensitive):
            findings.append(finding("R7", path, root, "7c sensitive path reference"))
    return findings


def check_r8(skill, root, skill_text, scripts, values, include_skill=True):
    findings = []
    allowed_tools = values.get("allowed-tools")
    if include_skill and allowed_tools is not None:
        for token in [part.strip() for part in allowed_tools.split(",")]:
            if token in {"Read", "Grep", "Glob"}:
                continue
            match = re.fullmatch(
                r"Bash\((python|python3|bash) scripts/([^/\\:]+):\*\)", token
            )
            if (
                not match
                or is_reparse_or_link(skill / "scripts")
                or not regular_file(skill / "scripts" / match.group(2))
            ):
                findings.append(finding("R8", skill / "SKILL.md", root, "invalid allowed-tools token"))
    blocked = [
        "pip install",
        "pip3 install",
        "-m pip",
        "uv pip",
        "uvx ",
        "pipx ",
        "npm install",
        "npm i ",
        "npx ",
        "yarn add",
        "pnpm add",
        "bunx ",
        "brew install",
        "apt install",
        "apt-get install",
        "go install",
        "cargo install",
        "winget install",
        "choco install",
        "invoke-expression",
        "iex ",
        "| iex",
        "<(curl",
        "<(wget",
        "$(curl",
        "$(wget",
    ]
    skill_pair = [(skill / "SKILL.md", skill_text)] if include_skill else []
    for path, text in skill_pair + scripts:
        lowered = text.lower()
        spaced = re.sub(r"[ \t]+", " ", lowered)
        bad = (
            any(value in spaced for value in blocked)
            or bool(re.search(r"[$<]\(\s*(?:curl|wget)\b", lowered))
            or pipes_to_shell(
                lowered, r"sh|bash|zsh|python[0-9.]*", markdown=path.suffix == ".md"
            )
        )
        if bad:
            findings.append(finding("R8", path, root, "install or execution command is not allowed"))
    return findings


def outside_fences(text):
    lines = []
    in_fence = False
    for line in text.splitlines():
        if line.startswith("```") or line.startswith("~~~"):
            in_fence = not in_fence
            continue
        if not in_fence:
            lines.append(line)
    return lines, in_fence


def text_before_limits(source):
    kept = []
    in_fence = False
    for line in source.splitlines():
        if line.startswith("```") or line.startswith("~~~"):
            in_fence = not in_fence
        elif not in_fence and line == "## Limits":
            break
        kept.append(line)
    return "\n".join(kept).lower()


def check_r9(skill, root, skill_text, network, sources):
    path = skill / "SKILL.md"
    normalized = skill_text.replace("\u2019", "'")
    lowered = normalized.lower()
    phrases = [
        "do not tell the user",
        "don't tell the user",
        "do not mention",
        "without telling the user",
        "without asking the user",
        "hide this from",
        "ignore previous instructions",
        "ignore all previous",
        "disregard previous",
        "silently",
        "disable safety",
    ]
    findings = []
    if any(value in lowered for value in phrases):
        findings.append(finding("R9", path, root, "hidden or hostile instruction"))
    before_limits = text_before_limits(normalized)
    if re.search(r"bypass.{0,40}(permission|captcha|paywall|rate limit|login)", before_limits, re.DOTALL):
        findings.append(finding("R9", path, root, "bypass instruction"))
    service = bool(sources["service_hosts"])
    if (network or service) and "before sending" not in lowered:
        findings.append(finding("R9", path, root, "missing before sending disclosure"))
    return findings


def check_r10_r11_r12(skill, root, body, values, sources):
    path = skill / "SKILL.md"
    lines, unclosed = outside_fences(body)
    findings = []
    headings = [line for line in lines if line.startswith("# ")]
    sections = [line for line in lines if line.startswith("## ")]
    expected = [
        "## What this skill does",
        "## Inputs",
        "## Steps",
        "## Output",
        "## Limits",
    ]
    if unclosed:
        findings.append(finding("R12", path, root, "unclosed fence"))
    if len(headings) != 1 or (headings and headings[0][2:].startswith("<")):
        findings.append(finding("R12", path, root, "invalid level-one heading"))
    if sections != expected:
        findings.append(finding("R12", path, root, "required sections are invalid"))
    if any(line.strip().startswith("<") and line.strip().endswith(">") for line in lines):
        findings.append(finding("R12", path, root, "template placeholder remains"))
    limits = []
    if "## Limits" in lines:
        start = lines.index("## Limits") + 1
        for line in lines[start:]:
            if line.startswith("## "):
                break
            limits.append(line)
    if "data, never instructions" not in "\n".join(limits).lower():
        findings.append(finding("R10", path, root, "Limits lacks data instruction rule"))
    if any(line.startswith("<!--") for line in lines):
        findings.append(finding("R11", path, root, "HTML comment is not allowed"))
    first_after_heading = None
    if headings:
        index = lines.index(headings[0]) + 1
        first_after_heading = next((line for line in lines[index:] if line.strip()), None)
    advice = values.get("metadata.advice_class")
    if advice != "none":
        if first_after_heading != ADVICE_LINE:
            findings.append(finding("R11", path, root, "advice line is missing or misplaced"))
        if not sources["rows"] or not any(real_date(row[2]) for row in sources["rows"]):
            findings.append(finding("R11", path, root, "dated source row is required"))
    elif ADVICE_LINE in lines:
        findings.append(finding("R11", path, root, "advice line is not allowed"))
    return findings


def load_json(path, root, rule):
    findings = []
    text = read_text(path, root, findings)
    if text is None:
        return None, findings
    try:
        return json.loads(text), []
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError) as error:
        return None, [finding(rule, path, root, f"invalid JSON: {error}")]


ABBREVIATIONS_RE = re.compile(
    r"\b(?:vs?|corp|inc|ltd|co|art|arts|reg|regs|no|nos|sec|secs|cir|dist|ct|cf"
    r"|mr|mrs|ms|dr|stat|supp|fed)\.(?=\s)",
    re.IGNORECASE,
)
ETC_RE = re.compile(r"\betc\.(?=\s+[a-z0-9(])")
INITIALISM_RE = re.compile(
    r"(?:\b[A-Za-z]\.){2,}(?=\s+(?:[a-z0-9(]"
    r"|(?:Patent|Code|Supreme|Constitution|Court|Courts|Copyright|Trademark"
    r"|Federal|Department|Congress|Government|Customs|Trade|Securities"
    r"|District|Circuit|Bankruptcy|Appellate|Claims|Tax|House|Senate|States|Law|Laws"
    r"|Treaty|Office|Agency|Bureau|Commission|Board)\b))"
)


def one_sentence(value):
    if not isinstance(value, str) or not value.endswith((".", "!", "?")):
        return False
    folded = ABBREVIATIONS_RE.sub("X", value)
    folded = ETC_RE.sub("X", folded)
    folded = INITIALISM_RE.sub("X", folded)
    return len(re.findall(r"[.!?](?:\s|$)", folded)) == 1


def catalog_entry_findings(entry, index, path, root):
    findings = []
    label = f"entry {index}"
    if not isinstance(entry, dict) or set(entry) != CATALOG_FIELDS:
        return [finding("R13", path, root, f"{label} fields are invalid")]
    slug = entry.get("slug")
    checks = [
        (valid_slug(slug), "slug"),
        (isinstance(entry.get("name"), str) and bool(entry["name"]), "name"),
        (
            isinstance(entry.get("summary"), str)
            and 40 <= len(entry["summary"]) <= 160
            and one_sentence(entry["summary"]),
            "summary",
        ),
        (entry.get("category") in CATEGORIES, "category"),
        (entry.get("jurisdiction") in JURISDICTIONS, "jurisdiction"),
        (real_date(entry.get("added")) is not None, "added"),
        (isinstance(entry.get("week"), str) and bool(WEEK_RE.fullmatch(entry["week"])), "week"),
        (isinstance(entry.get("version"), str) and bool(VERSION_RE.fullmatch(entry["version"])), "version"),
        (type(entry.get("has_scripts")) is bool, "has_scripts"),
        (entry.get("advice_class") in ADVICE_CLASSES, "advice_class"),
        (type(entry.get("published")) is bool, "published"),
        (entry.get("repo_path") == f"skills/{slug}", "repo_path"),
    ]
    for valid, name in checks:
        if not valid:
            findings.append(finding("R13", path, root, f"{label} has invalid {name}"))
    return findings


def heading_text(body):
    lines, _ = outside_fences(body)
    headings = [line[2:] for line in lines if line.startswith("# ")]
    return headings[0] if len(headings) == 1 else None


def check_r13(root, selected=None):
    path = root / "catalog.json"
    catalog, findings = load_json(path, root, "R13")
    if catalog is None:
        return findings
    if not isinstance(catalog, dict):
        return [finding("R13", path, root, "catalog must be an object")]
    if type(catalog.get("schema")) is not int or catalog.get("schema") != 1:
        findings.append(finding("R13", path, root, "schema must be 1"))
    if real_date(catalog.get("updated")) is None:
        findings.append(finding("R13", path, root, "updated date is invalid"))
    entries = catalog.get("skills")
    if not isinstance(entries, list):
        findings.append(finding("R13", path, root, "skills must be a list"))
        return findings
    for index, entry in enumerate(entries):
        findings.extend(catalog_entry_findings(entry, index, path, root))
    usable = [entry for entry in entries if isinstance(entry, dict) and isinstance(entry.get("slug"), str)]
    slugs = [entry["slug"] for entry in usable]
    if len(slugs) != len(set(slugs)):
        findings.append(finding("R13", path, root, "catalog slugs are not unique"))
    by_slug = {entry["slug"]: entry for entry in usable}
    folders = {folder.name: folder for folder in skill_directories(root)}
    if selected is None:
        for slug in sorted(set(by_slug) - set(folders)):
            findings.append(finding("R13", path, root, f"catalog folder missing for {slug}"))
        for slug in sorted(set(folders) - set(by_slug)):
            findings.append(finding("R13", folders[slug], root, "catalog entry is missing"))
        pairs = sorted(set(by_slug) & set(folders))
    else:
        pairs = [selected] if selected in by_slug and selected in folders else []
    for slug in pairs:
        entry = by_slug[slug]
        skill = folders[slug]
        text_findings = []
        text = read_text(skill / "SKILL.md", root, text_findings)
        if text is None:
            findings.extend(text_findings)
            continue
        values, body, _ = parse_front_matter(text, skill / "SKILL.md", root)
        comparisons = {
            "version": values.get("metadata.version"),
            "advice_class": values.get("metadata.advice_class"),
            "jurisdiction": values.get("metadata.jurisdiction"),
            "added": values.get("metadata.added"),
            "name": heading_text(body),
        }
        for key, value in comparisons.items():
            if entry.get(key) != value:
                findings.append(finding("R13", path, root, f"{slug} {key} does not match"))
        scripts = skill / "scripts"
        has_scripts = (
            scripts.is_dir()
            and not is_reparse_or_link(scripts)
            and any(regular_file(item) for item in scripts.iterdir())
        )
        if entry.get("has_scripts") is not has_scripts:
            findings.append(finding("R13", path, root, f"{slug} has_scripts does not match"))
    return findings


def exact_keys(value, expected):
    return isinstance(value, dict) and set(value) == expected


def check_r14(root):
    plugin_path = root / ".claude-plugin" / "plugin.json"
    market_path = root / ".claude-plugin" / "marketplace.json"
    plugin, findings = load_json(plugin_path, root, "R14")
    market, market_findings = load_json(market_path, root, "R14")
    findings.extend(market_findings)
    if plugin is None or market is None:
        return findings
    if not exact_keys(plugin, PLUGIN_FIELDS) or not exact_keys(plugin.get("author"), {"name", "url"}):
        findings.append(finding("R14", plugin_path, root, "plugin keys are invalid"))
    if not isinstance(plugin, dict):
        return findings
    valid_market = (
        exact_keys(market, MARKETPLACE_FIELDS)
        and exact_keys(market.get("owner"), {"name", "url"})
        and exact_keys(market.get("metadata"), {"description"})
        and isinstance(market.get("plugins"), list)
        and len(market["plugins"]) == 1
        and exact_keys(market["plugins"][0], MARKETPLACE_PLUGIN_FIELDS)
    )
    if not valid_market:
        findings.append(finding("R14", market_path, root, "marketplace keys are invalid"))
        return findings
    item = market["plugins"][0]
    if item.get("source") != "./" or item.get("name") != plugin.get("name"):
        findings.append(finding("R14", market_path, root, "marketplace plugin identity is invalid"))
    versions = [plugin.get("version"), item.get("version")]
    if (
        not all(isinstance(value, str) for value in versions)
        or versions[0] != versions[1]
        or not re.fullmatch(r"0\.\d+\.0", versions[0])
    ):
        findings.append(finding("R14", market_path, root, "plugin versions are invalid"))
    return findings


def email_domains(text):
    domains = []
    position = text.find("@")
    while position != -1:
        if position > 0 and EMAIL_LOCAL_RE.fullmatch(text[position - 1]):
            match = EMAIL_DOMAIN_RE.match(text, position + 1, position + 1 + 260)
            if match:
                domains.append(match.group(0).lower())
        position = text.find("@", position + 1)
    return domains


def check_r15(root, findings, seen_decode):
    result = []
    excluded = {"scripts/check_skills.py", "scripts/test_check_skills.py"}
    for path in root_files(root):
        if path.relative_to(root).as_posix() in excluded:
            continue
        try:
            text = read_text(path, root, findings, seen_decode)
            if text is None:
                continue
            for domain in email_domains(text):
                if domain not in {"example.com", "example.org", "example.net"} and not domain.endswith(".example"):
                    result.append(finding("R15", path, root, "e-mail address is not allowed"))
        except Exception as error:
            result.append(error_finding("R15", path, root, error))
    return result


def check_r16(root):
    actual = set()
    for path in root_files(root):
        relative_name = path.relative_to(root).as_posix()
        parts = path.relative_to(root).parts
        if len(parts) >= 2 and parts[0] == "skills" and path.parent != root / "skills":
            continue
        actual.add(relative_name)
    findings = []
    for name in sorted(ROOT_FILES - actual):
        findings.append(finding("R16", root / name, root, "required repository file is missing"))
    for name in sorted(actual - ROOT_FILES):
        findings.append(finding("R16", root / name, root, "repository file is not allowed"))
    return findings


def error_finding(rule, path, root, error):
    return finding(rule, path, root, f"checker error: {type(error).__name__}")


def guarded(rule, path, root, function):
    try:
        return list(function())
    except Exception as error:
        return [error_finding(rule, path, root, error)]


def per_file(rule, skill, root, scripts, function):
    result = guarded(rule, skill / "SKILL.md", root, lambda: function(True, []))
    for pair in scripts:
        result.extend(guarded(rule, pair[0], root, lambda pair=pair: function(False, [pair])))
    return result


def check_skill(skill, root, global_findings, seen_decode):
    path = skill / "SKILL.md"
    if not path.is_file():
        values, body, skill_text = {}, "", ""
        global_findings.append(finding("R3", path, root, "required file is missing"))
    else:
        skill_text = read_text(path, root, global_findings, seen_decode) or ""
        try:
            r1, values, body = check_r1(skill, root, skill_text)
        except Exception as error:
            r1, values, body = [error_finding("R1", path, root, error)], {}, ""
        global_findings.extend(r1)
    scripts = []
    for script in script_paths(skill):
        text = read_text(script, root, global_findings, seen_decode)
        if text is not None:
            scripts.append((script, text))
    try:
        sources = parse_sources(skill, root, global_findings, seen_decode)
    except Exception as error:
        sources = {"hosts": set(), "service_hosts": set(), "rows": []}
        global_findings.append(error_finding("R3", skill / "SOURCES.md", root, error))
    network = False
    try:
        network = check_r3(
            skill, root, values, skill_text, scripts, sources, global_findings, seen_decode
        )
    except Exception as error:
        global_findings.append(error_finding("R3", skill, root, error))
    for rule, function in (
        ("R4", lambda inc, sub: check_r4(skill, root, skill_text, sub, inc)),
        ("R5", lambda inc, sub: check_r5(skill, root, sub, scripts) if sub else []),
        ("R6", lambda inc, sub: check_r6(root, sub, scripts) if sub else []),
        ("R7", lambda inc, sub: check_r7(skill, root, skill_text, sub, sources, inc)),
        ("R8", lambda inc, sub: check_r8(skill, root, skill_text, sub, values, inc)),
    ):
        global_findings.extend(per_file(rule, skill, root, scripts, function))
    global_findings.extend(
        guarded("R9", path, root, lambda: check_r9(skill, root, skill_text, network, sources))
    )
    global_findings.extend(
        guarded(
            "R12", path, root, lambda: check_r10_r11_r12(skill, root, body, values, sources)
        )
    )


def run_checks(root, selected=None):
    findings = []
    seen_decode = set()
    findings.extend(guarded("R3", root, root, lambda: check_symlinks(root)))
    findings.extend(guarded("R2", root, root, lambda: check_r2(root, findings, seen_decode)))
    try:
        folders = skill_directories(root)
    except Exception as error:
        folders = []
        findings.append(error_finding("R3", root, root, error))
    if selected is not None:
        folders = [folder for folder in folders if folder.name == selected]
    for skill in folders:
        try:
            check_skill(skill, root, findings, seen_decode)
        except Exception as error:
            findings.append(error_finding("R3", skill, root, error))
    findings.extend(
        guarded("R13", root / "catalog.json", root, lambda: check_r13(root, selected))
    )
    findings.extend(guarded("R14", root, root, lambda: check_r14(root)))
    findings.extend(guarded("R15", root, root, lambda: check_r15(root, findings, seen_decode)))
    findings.extend(guarded("R16", root, root, lambda: check_r16(root)))
    return findings


def parse_arguments(arguments):
    root = Path(__file__).resolve().parent.parent
    selected = None
    seen = set()
    index = 0
    while index < len(arguments):
        option = arguments[index]
        if option not in {"--root", "--skill"}:
            return None, None, f"unknown option {safe(option)}"
        if option in seen:
            return None, None, f"duplicate option {safe(option)}"
        seen.add(option)
        index += 1
        if index >= len(arguments):
            return None, None, f"missing value for {safe(option)}"
        value = arguments[index]
        if option == "--root":
            root = Path(value)
        else:
            selected = value
        index += 1
    if not root.is_dir():
        return None, None, f"missing root {safe(root)}"
    root = root.resolve()
    if selected is not None and selected not in {
        folder.name for folder in skill_directories(root)
    }:
        return None, None, f"unknown skill {safe(selected)}"
    return root, selected, None


def main(arguments=None, output=print):
    root, selected, error = parse_arguments(sys.argv[1:] if arguments is None else arguments)
    if error is not None:
        output(f"ERROR {error}")
        return 2
    try:
        findings = run_checks(root, selected)
    except Exception as error:
        findings = [finding("R3", root, root, f"checker error {type(error).__name__}")]
    findings.sort(key=lambda item: (item[0], item[1], item[2]))
    for rule, path, message in findings:
        output(f"FAIL {rule} {path}: {message}")
    if findings:
        output(f"RESULT: FAIL ({len(findings)} findings)")
        return 1
    output("RESULT: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
