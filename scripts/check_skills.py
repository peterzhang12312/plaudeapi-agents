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


def regular_file(path):
    return path.is_file() and not path.is_symlink()


def read_text(path, root, findings, seen_decode=None):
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
        if current_path == Path(root):
            directories[:] = [
                name for name in directories if name not in {".git", "__pycache__"}
            ]
        else:
            directories[:] = [name for name in directories if name != "__pycache__"]
        for name in names:
            path = current_path / name
            if path.is_symlink():
                continue
            if not ignored_parts(path, root):
                files.append(path)
    return files


def skill_directories(root):
    skills = root / "skills"
    if not skills.is_dir():
        return []
    return sorted(
        path
        for path in skills.iterdir()
        if path.is_dir() and not path.is_symlink() and path.name != "__pycache__"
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
    if not scripts.is_dir() or scripts.is_symlink():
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
        directories[:] = [name for name in directories if name != "__pycache__"]
        for name in names:
            path = current_path / name
            if path.is_symlink():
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
            if path.is_symlink():
                findings.append(finding("R3", path, root, "symlink is not allowed"))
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
        text = read_text(path, root, findings, seen_decode)
        if text is None:
            continue
        lowered = text.casefold()
        for word in blocked:
            if word.casefold() in lowered:
                result.append(finding("R2", path, root, "blocked word found"))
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


def resolve(node, imports):
    chain = attribute_chain(node)
    if not chain:
        return []
    bases = imports.get(chain[0], {chain[0]})
    return [".".join([base] + chain[1:]) for base in sorted(bases)]


def build_imports(tree):
    imports = {}

    def add(name, target):
        imports.setdefault(name, set()).add(target)

    nodes = list(ast.walk(tree))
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
    for _ in range(3):
        for node in nodes:
            if isinstance(node, ast.Assign) and isinstance(node.value, (ast.Name, ast.Attribute)):
                targets = resolve(node.value, imports)
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        for value in targets:
                            add(target.id, value)
    return imports


def python_secret_names(text):
    names = set()
    tree = python_tree(text)
    if tree is None:
        return names
    imports = build_imports(tree)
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


def check_r4(skill, root, skill_text, scripts):
    findings = []
    paid = [
        "api key required",
        "requires a paid",
        "requires an api key",
        "sign up for a paid",
    ]
    for path, text in [(skill / "SKILL.md", skill_text)] + scripts:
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


def check_r5(skill, root, scripts):
    findings = []
    local_modules = {path.stem for path, _ in scripts if path.suffix == ".py"}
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


def false_constant(node):
    return isinstance(node, ast.Constant) and (
        node.value is None
        or node.value is False
        or (type(node.value) is int and node.value == 0)
    )


def dict_enables_shell(node):
    if not isinstance(node, ast.Dict):
        return False
    for key, value in zip(node.keys, node.values):
        if isinstance(key, ast.Constant) and key.value == "shell" and not false_constant(value):
            return True
    return False


def python_dangerous(tree):
    imports = build_imports(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name.split(".")[0] in {"ctypes", "_ctypes"} for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            if top in {"ctypes", "_ctypes"}:
                return True
            if top in SENSITIVE_MODULES and any(alias.name == "*" for alias in node.names):
                return True
        elif isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load) and node.id in DANGEROUS_BARE:
                return True
        elif isinstance(node, ast.Call):
            names = resolve(node.func, imports)
            for name in names:
                if name in DANGEROUS_CALLS or name.startswith(DANGEROUS_PREFIXES):
                    return True
            if "getattr" in names or "builtins.getattr" in names:
                if node.args:
                    for target in resolve(node.args[0], imports):
                        if target.split(".")[0] in SENSITIVE_MODULES | {"__builtins__"}:
                            return True
            for keyword in node.keywords:
                if keyword.arg == "shell" and not false_constant(keyword.value):
                    return True
                if keyword.arg is None:
                    if dict_enables_shell(keyword.value):
                        return True
                    if not isinstance(keyword.value, ast.Dict) and any(
                        name.startswith("subprocess.") for name in names
                    ):
                        return True
    return False


def pipes_to_shell(text, shells):
    joined = re.sub(r"\\\r?\n", " ", text)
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
        if python_dangerous(tree):
            findings.append(finding("R6", path, root, "dangerous Python operation"))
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


PATH_BUILDERS = {"os.path.join", "pathlib.Path", "pathlib.PurePath"}


def joined_path_strings(text):
    tree = python_tree(text)
    if tree is None:
        return []
    imports = build_imports(tree)
    result = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        if not any(name in PATH_BUILDERS for name in resolve(node.func, imports)):
            continue
        if all(isinstance(arg, ast.Constant) and isinstance(arg.value, str) for arg in node.args):
            result.append("/".join(arg.value.strip("/\\") for arg in node.args))
    return result


def check_r7(skill, root, skill_text, scripts, sources):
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
    for path, text in [(skill / "SKILL.md", skill_text)] + scripts:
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
            scanned = text + "\n" + "\n".join("/" + value for value in joined_path_strings(text))
        if any(value in scanned for value in sensitive):
            findings.append(finding("R7", path, root, "7c sensitive path reference"))
    return findings


def check_r8(skill, root, skill_text, scripts, values):
    findings = []
    allowed_tools = values.get("allowed-tools")
    if allowed_tools is not None:
        for token in [part.strip() for part in allowed_tools.split(",")]:
            if token in {"Read", "Grep", "Glob"}:
                continue
            match = re.fullmatch(
                r"Bash\((python|python3|bash) scripts/([^/\\:]+):\*\)", token
            )
            if not match or not (skill / "scripts" / (match.group(2) if match else "")).is_file():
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
    for path, text in [(skill / "SKILL.md", skill_text)] + scripts:
        lowered = text.lower()
        spaced = re.sub(r"[ \t]+", " ", lowered)
        bad = (
            any(value in spaced for value in blocked)
            or bool(re.search(r"[$<]\(\s*(?:curl|wget)\b", lowered))
            or pipes_to_shell(lowered, r"sh|bash|zsh|python[0-9.]*")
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


def one_sentence(value):
    if not isinstance(value, str) or not value.endswith((".", "!", "?")):
        return False
    folded = re.sub(r"(?:\b[A-Za-z]\.){2,}(?=\s+\S)", "X", value)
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
            and not scripts.is_symlink()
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
        text = read_text(path, root, findings, seen_decode)
        if text is None:
            continue
        for domain in email_domains(text):
            if domain not in {"example.com", "example.org", "example.net"} and not domain.endswith(".example"):
                result.append(finding("R15", path, root, "e-mail address is not allowed"))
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


def check_skill(skill, root, global_findings, seen_decode):
    path = skill / "SKILL.md"
    if not path.is_file():
        values, body, skill_text = {}, "", ""
        global_findings.append(finding("R3", path, root, "required file is missing"))
    else:
        skill_text = read_text(path, root, global_findings, seen_decode) or ""
        r1, values, body = check_r1(skill, root, skill_text)
        global_findings.extend(r1)
    scripts = []
    for script in script_paths(skill):
        text = read_text(script, root, global_findings, seen_decode)
        if text is not None:
            scripts.append((script, text))
    sources = parse_sources(skill, root, global_findings, seen_decode)
    network = check_r3(
        skill,
        root,
        values,
        skill_text,
        scripts,
        sources,
        global_findings,
        seen_decode,
    )
    global_findings.extend(check_r4(skill, root, skill_text, scripts))
    global_findings.extend(check_r5(skill, root, scripts))
    global_findings.extend(check_r6(root, scripts))
    global_findings.extend(check_r7(skill, root, skill_text, scripts, sources))
    global_findings.extend(check_r8(skill, root, skill_text, scripts, values))
    global_findings.extend(check_r9(skill, root, skill_text, network, sources))
    global_findings.extend(check_r10_r11_r12(skill, root, body, values, sources))


def run_checks(root, selected=None):
    findings = []
    seen_decode = set()
    findings.extend(check_symlinks(root))
    findings.extend(check_r2(root, findings, seen_decode))
    folders = skill_directories(root)
    if selected is not None:
        folders = [folder for folder in folders if folder.name == selected]
    for skill in folders:
        check_skill(skill, root, findings, seen_decode)
    findings.extend(check_r13(root, selected))
    findings.extend(check_r14(root))
    findings.extend(check_r15(root, findings, seen_decode))
    findings.extend(check_r16(root))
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
