import ast
from datetime import date
import json
import os
from pathlib import Path
import re
import stat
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
    ".gitattributes",
    ".gitignore",
    "LICENSE",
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
    if values.get("license") != "MIT":
        findings.append(finding("R1", path, root, "license must be MIT"))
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


def python_tree(text):
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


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
    imports = {}

    def add(name, target):
        values = imports.setdefault(name, set())
        if target in values:
            return False
        values.add(target)
        return True

    nodes = list(ast.walk(tree))
    assigns = []
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if alias.asname:
                    add(alias.asname, alias.name)
                else:
                    add(top, top)
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                if alias.name != "*":
                    add(alias.asname or alias.name, f"{node.module}.{alias.name}")
        elif isinstance(node, ast.Assign) and isinstance(node.value, (ast.Name, ast.Attribute)):
            assigns.append(node)
    for _ in range(64):
        changed = False
        for node in assigns:
            targets = resolve(node.value, imports)
            for target in node.targets:
                if isinstance(target, ast.Name):
                    for value in targets:
                        if add(target.id, value):
                            changed = True
        if not changed:
            return imports
    raise CannotCheck("alias chain is too long")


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


def check_r5(skill, root, scripts, all_scripts=None):
    findings = []
    pool = scripts if all_scripts is None else all_scripts
    local_modules = {path.stem for path, _ in pool if path.suffix == ".py"}
    for path, text in scripts:
        if path.suffix != ".py":
            continue
        tree = python_tree(text)
        if tree is None:
            continue
        imported = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported.append(node.module.split(".")[0])
        for module in sorted(set(imported)):
            if module not in sys.stdlib_module_names and module not in local_modules:
                findings.append(finding("R5", path, root, f"non-standard import {module}"))
    return findings


DANGEROUS_BARE = {"eval", "exec", "compile", "__import__"}
DANGEROUS_CALLS = (
    {
        "os.system",
        "os.popen",
        "importlib.import_module",
        "importlib.util.spec_from_file_location",
        "importlib.util.module_from_spec",
        "importlib.util.spec_from_loader",
        "pickle.load",
        "pickle.loads",
        "pickle.Unpickler",
        "_pickle.load",
        "_pickle.loads",
        "_pickle.Unpickler",
        "marshal.load",
        "marshal.loads",
        "pty.spawn",
        "asyncio.create_subprocess_shell",
        "asyncio.create_subprocess_exec",
        "asyncio.subprocess.create_subprocess_shell",
        "asyncio.subprocess.create_subprocess_exec",
        "os.startfile",
        "os.fork",
        "os.forkpty",
        "sys.modules",
        "sys.meta_path",
        "sys.path_hooks",
        "sys.settrace",
        "sys.setprofile",
        "sys.addaudithook",
        "sys.breakpointhook",
    }
    | DANGEROUS_BARE
    | {
        prefix + "." + name
        for prefix in ("builtins", "__builtins__")
        for name in DANGEROUS_BARE
    }
)
DANGEROUS_PREFIXES = (
    "os.exec",
    "os.spawn",
    "os.posix_spawn",
    "runpy.",
    "importlib.machinery.",
    "sys._",
)
SENSITIVE_MODULES = {
    "os",
    "importlib",
    "pickle",
    "_pickle",
    "marshal",
    "runpy",
    "ctypes",
    "_ctypes",
    "builtins",
    "subprocess",
    "pty",
}


DANGEROUS_ATTRS = {
    "__globals__",
    "__builtins__",
    "__subclasses__",
    "__import__",
    "__class__",
    "__mro__",
    "__bases__",
    "__base__",
    "__dict__",
    "__getattribute__",
    "__code__",
    "__closure__",
    "__loader__",
    "__spec__",
    "__self__",
    "__reduce__",
    "__reduce_ex__",
    "f_globals",
    "f_locals",
    "f_builtins",
    "f_back",
    "f_code",
    "gi_frame",
    "gi_code",
    "cr_frame",
    "cr_code",
    "ag_frame",
    "ag_code",
    "tb_frame",
    "subprocess_shell",
    "subprocess_exec",
    "create_subprocess_shell",
    "create_subprocess_exec",
}
DANGEROUS_NAMES = {"__builtins__", "__loader__", "__spec__"}
UNCHECKABLE_MODULES = {
    "importlib",
    "imp",
    "zipimport",
    "pkgutil",
    "ctypes",
    "_ctypes",
    "marshal",
    "pickle",
    "_pickle",
    "cPickle",
    "shelve",
    "code",
    "codeop",
    "runpy",
    "pty",
    "multiprocessing",
    "_posixsubprocess",
    "_winapi",
    "inspect",
    "gc",
    "timeit",
    "cProfile",
    "profile",
    "pdb",
    "bdb",
    "trace",
    "doctest",
    "tkinter",
    "_tkinter",
    "venv",
    "ensurepip",
}
ESCAPE_MODULES = {"os", "subprocess", "builtins", "sys", "importlib", "pty"}
REFLECTION_CALLS = {"getattr", "setattr", "delattr"}
DANGEROUS = "dangerous Python operation"
UNCHECKABLE = "Python construct cannot be checked statically"
SUBPROCESS_ATTRS = {
    "run",
    "Popen",
    "call",
    "check_call",
    "check_output",
    "getoutput",
    "getstatusoutput",
}
FUNCTION_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)


def false_constant(node):
    return isinstance(node, ast.Constant) and (
        node.value is None
        or node.value is False
        or (type(node.value) is int and node.value == 0)
    )


def attr_name_dangerous(target, attr):
    full = target + "." + attr
    return (
        full in DANGEROUS_CALLS
        or full.startswith(DANGEROUS_PREFIXES)
        or attr in DANGEROUS_BARE
        or attr in DANGEROUS_ATTRS
        or attr in {"system", "popen", "import_module", "modules", "startfile"}
        or attr.startswith(("posix_spawn", "spawn", "exec"))
        or (target.split(".")[0] == "subprocess" and attr in SUBPROCESS_ATTRS)
    )


def sensitive_target(name):
    return name.split(".")[0] in SENSITIVE_MODULES | {"__builtins__"}


def python_bindings(tree):
    result = {}

    def add(name, value=None):
        result.setdefault(name, []).append(value)

    parents = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            parent = parents.get(node)
            if isinstance(parent, ast.Assign) and parent.targets == [node]:
                add(node.id, parent.value)
            elif isinstance(parent, ast.AnnAssign) and parent.target is node and parent.value:
                add(node.id, parent.value)
            else:
                add(node.id)
        elif isinstance(node, ast.arg):
            add(node.arg)
        elif isinstance(node, FUNCTION_NODES + (ast.ClassDef,)):
            add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            for name in node.names:
                add(name)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            add(node.name)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            add(node.rest)
    return parents, result


def scope_names(scope):
    names = set()
    declared = set()
    if isinstance(scope, FUNCTION_NODES + (ast.Lambda,)):
        arguments = scope.args
        for arg in arguments.posonlyargs + arguments.args + arguments.kwonlyargs:
            names.add(arg.arg)
        for arg in (arguments.vararg, arguments.kwarg):
            if arg is not None:
                names.add(arg.arg)
    stack = [scope.body] if isinstance(scope, ast.Lambda) else list(scope.body)
    while stack:
        node = stack.pop()
        if isinstance(node, FUNCTION_NODES + (ast.ClassDef,)):
            names.add(node.name)
            continue
        if isinstance(node, ast.Lambda):
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.add(node.id)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            declared.update(node.names)
        stack.extend(ast.iter_child_nodes(node))
    return names - declared


def python_dangerous(tree):
    imports = build_imports(tree)
    parents, bindings = python_bindings(tree)
    scope_cache = {}
    constraints = []

    def in_body(child, scope):
        if isinstance(scope, ast.Lambda):
            return child is scope.body
        return child in scope.body

    def locally_bound(node):
        child = node
        current = parents.get(node)
        while current is not None:
            if isinstance(current, FUNCTION_NODES + (ast.Lambda,)) and in_body(child, current):
                if current not in scope_cache:
                    scope_cache[current] = scope_names(current)
                if node.id in scope_cache[current]:
                    return True
            child, current = current, parents.get(current)
        return False

    def enclosing_function(node):
        child = node
        current = parents.get(node)
        while current is not None:
            if isinstance(current, FUNCTION_NODES + (ast.Lambda,)) and in_body(child, current):
                return current
            child, current = current, parents.get(current)
        return None

    def once_value(name):
        values = bindings.get(name)
        if values and len(values) == 1:
            return values[0]
        return None

    def safe_unpack_use(node):
        parent = parents.get(node)
        if isinstance(parent, ast.keyword) and parent.arg is None:
            return True
        if isinstance(parent, ast.Dict):
            return any(
                key is None and value is node for key, value in zip(parent.keys, parent.values)
            )
        return False

    def all_uses_unpack(name, within=None):
        for node in ast.walk(within if within is not None else tree):
            if isinstance(node, ast.Name) and node.id == name:
                if isinstance(node.ctx, ast.Load):
                    if not safe_unpack_use(node):
                        return False
        return True

    def dict_ok(node):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if key is None:
                    if not dict_name_ok(value):
                        return False
                elif not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
                    return False
                elif key.value == "shell" and not false_constant(value):
                    return False
            return True
        return False

    def dict_name_ok(node):
        if isinstance(node, ast.Dict):
            return dict_ok(node)
        if isinstance(node, ast.Name):
            value = once_value(node.id)
            return isinstance(value, ast.Dict) and dict_ok(value) and all_uses_unpack(node.id)
        return False

    def tracked_parameter(node, kind):
        function = enclosing_function(node)
        if (
            not isinstance(function, FUNCTION_NODES)
            or not isinstance(parents.get(function), ast.Module)
            or function.decorator_list
            or len(bindings.get(function.name, [])) != 1
        ):
            return False
        arguments = function.args
        if node.id not in [
            arg.arg for arg in arguments.posonlyargs + arguments.args + arguments.kwonlyargs
        ]:
            return False
        for inner in ast.walk(function):
            if isinstance(inner, ast.Name) and inner.id == node.id:
                if isinstance(inner.ctx, ast.Store):
                    return False
        if kind == "opts" and not all_uses_unpack(node.id, function):
            return False
        constraints.append((function, node.id, kind))
        return True

    def shell_value_ok(node):
        if false_constant(node):
            return True
        if isinstance(node, ast.Name):
            value = once_value(node.id)
            if value is not None and false_constant(value):
                return True
            return tracked_parameter(node, "shell")
        return False

    def opts_value_ok(node):
        if isinstance(node, ast.Name):
            value = once_value(node.id)
            if isinstance(value, ast.Dict):
                return dict_ok(value) and all_uses_unpack(node.id)
            return tracked_parameter(node, "opts")
        return dict_ok(node)

    def call_argument(call, function, parameter):
        for keyword in call.keywords:
            if keyword.arg == parameter:
                return keyword.value
        arguments = function.args
        positional = [arg.arg for arg in arguments.posonlyargs + arguments.args]
        if parameter in positional:
            index = positional.index(parameter)
            if index < len(call.args):
                return call.args[index]
            offset = index - (len(positional) - len(arguments.defaults))
            return arguments.defaults[offset] if offset >= 0 else None
        names = [arg.arg for arg in arguments.kwonlyargs]
        return arguments.kw_defaults[names.index(parameter)]

    def constraints_hold():
        for function, parameter, kind in constraints:
            for node in ast.walk(tree):
                if not (
                    isinstance(node, ast.Name)
                    and isinstance(node.ctx, ast.Load)
                    and node.id == function.name
                ):
                    continue
                call = parents.get(node)
                if not (isinstance(call, ast.Call) and call.func is node):
                    return False
                if any(isinstance(arg, ast.Starred) for arg in call.args) or any(
                    keyword.arg is None for keyword in call.keywords
                ):
                    return False
                value = call_argument(call, function, parameter)
                if value is None:
                    continue
                if kind == "shell":
                    ok = false_constant(value) or (
                        isinstance(value, ast.Name)
                        and once_value(value.id) is not None
                        and false_constant(once_value(value.id))
                    )
                else:
                    ok = (isinstance(value, ast.Dict) and dict_ok(value)) or (
                        isinstance(value, ast.Name)
                        and isinstance(once_value(value.id), ast.Dict)
                        and dict_ok(once_value(value.id))
                        and all_uses_unpack(value.id)
                    )
                if not ok:
                    return False
        return True

    def is_call_func(node):
        parent = parents.get(node)
        return isinstance(parent, ast.Call) and parent.func is node

    def escape_allowed(node):
        parent = parents.get(node)
        if isinstance(parent, ast.Attribute) and parent.value is node:
            return True
        if isinstance(parent, ast.Call) and parent.args and parent.args[0] is node:
            names = resolve(parent.func, imports)
            return bool(names) and all(name in {"getattr", "hasattr"} for name in names)
        return False

    def common(node):
        for name in resolve(node, imports):
            if name in DANGEROUS_CALLS or name.startswith(DANGEROUS_PREFIXES):
                return DANGEROUS
            bare = name.replace("builtins.", "", 1)
            if bare in {"globals", "locals"}:
                return UNCHECKABLE
            if bare in REFLECTION_CALLS and not is_call_func(node):
                return UNCHECKABLE
            parts = name.split(".")
            if (
                len(parts) == 2
                and parts[0] == "subprocess"
                and parts[1] in SUBPROCESS_ATTRS
                and not is_call_func(node)
            ):
                return UNCHECKABLE
        return ""

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name.split(".")[0] in UNCHECKABLE_MODULES for alias in node.names):
                return UNCHECKABLE
        elif isinstance(node, ast.ImportFrom):
            top = (node.module or "").split(".")[0]
            if node.level == 0 and top in UNCHECKABLE_MODULES:
                return UNCHECKABLE
            if top in SENSITIVE_MODULES and any(alias.name == "*" for alias in node.names):
                return UNCHECKABLE
        elif isinstance(node, ast.Name):
            if not isinstance(node.ctx, ast.Load):
                continue
            if node.id in DANGEROUS_NAMES:
                return UNCHECKABLE
            if node.id in DANGEROUS_BARE and locally_bound(node):
                continue
            reason = common(node)
            if reason:
                return reason
            if node.id in imports and any(
                name in ESCAPE_MODULES for name in resolve(node, imports)
            ):
                if not escape_allowed(node):
                    return UNCHECKABLE
        elif isinstance(node, ast.Attribute):
            if node.attr in DANGEROUS_ATTRS:
                return UNCHECKABLE
            reason = common(node)
            if reason:
                return reason
        elif isinstance(node, ast.Call):
            names = resolve(node.func, imports)
            bares = {name.replace("builtins.", "", 1) for name in names}
            if bares & REFLECTION_CALLS:
                if len(node.args) < 2 or any(isinstance(a, ast.Starred) for a in node.args):
                    return UNCHECKABLE
                attribute = node.args[1]
                if not (isinstance(attribute, ast.Constant) and isinstance(attribute.value, str)):
                    return UNCHECKABLE
                if attribute.value in DANGEROUS_ATTRS | DANGEROUS_BARE | DANGEROUS_NAMES:
                    return DANGEROUS
                targets = [
                    name for name in resolve(node.args[0], imports) if sensitive_target(name)
                ]
                if targets and bares & {"setattr", "delattr"}:
                    return DANGEROUS
                if any(attr_name_dangerous(name, attribute.value) for name in targets):
                    return DANGEROUS
            if bares & {"vars"}:
                if not node.args:
                    return UNCHECKABLE
                resolved = resolve(node.args[0], imports)
                if any(sensitive_target(name) for name in resolved) or (
                    isinstance(node.args[0], ast.Name) and node.args[0].id in imports
                ):
                    return DANGEROUS
            if any(name in {"operator.attrgetter", "operator.methodcaller"} for name in names):
                if "operator.methodcaller" in names:
                    arguments = node.args[:1]
                else:
                    arguments = node.args
                for argument in arguments:
                    if not (isinstance(argument, ast.Constant) and isinstance(argument.value, str)):
                        return UNCHECKABLE
                    last = argument.value.split(".")[-1]
                    if attr_name_dangerous("operator", last):
                        return DANGEROUS
            for keyword in node.keywords:
                if keyword.arg == "shell":
                    if not shell_value_ok(keyword.value):
                        return DANGEROUS
                elif keyword.arg is None:
                    if isinstance(keyword.value, ast.Dict):
                        if not dict_ok(keyword.value):
                            return DANGEROUS
                    elif any(name.startswith("subprocess.") for name in names):
                        if not opts_value_ok(keyword.value):
                            return DANGEROUS
    return "" if constraints_hold() else DANGEROUS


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


def check_r6(root, scripts):
    findings = []
    for path, text in scripts:
        if path.suffix == ".sh":
            if (
                re.search(r"(?<![\w-])(?:eval|sudo)(?=\s)", text)
                or shell_rm_dangerous(text)
                or pipes_to_shell(text.lower(), r"sh|bash|zsh|dash|ksh|python[0-9.]*")
            ):
                findings.append(finding("R6", path, root, "dangerous shell operation"))
            continue
        tree = python_tree(text)
        if tree is None:
            findings.append(finding("R6", path, root, "Python script does not parse"))
            continue
        try:
            reason = python_dangerous(tree)
        except (RecursionError, CannotCheck):
            reason = UNCHECKABLE
        if reason:
            findings.append(finding("R6", path, root, reason))
    return findings


def url_allowed(url):
    parsed = split_url(url)
    if parsed is None:
        return False
    host = url_host(url)
    if host == "plaudeapi.com":
        return True
    repo = "/peterzhang12312-jpg/plaudeapi-agents"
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
        ("R6", lambda inc, sub: check_r6(root, sub) if sub else []),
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
