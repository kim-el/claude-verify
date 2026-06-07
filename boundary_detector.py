#!/usr/bin/env python3
"""Boundary Detector — scans source files for external dependencies that need mocking.

Outputs a structured JSON report of boundaries organized by mock difficulty.
Used by /verify --e2e to decide which mocks to build.
"""
import ast, os, sys, json, re
from pathlib import Path
from collections import defaultdict

# ── Detection patterns ──

SHELL_CALLS = {
    "subprocess.run", "subprocess.Popen", "subprocess.call", "subprocess.check_call",
    "subprocess.check_output", "os.system", "os.popen", "os.exec", "commands.getoutput",
    "pexpect.spawn", "sh.", "plumbum",
    # JS/TS
    "exec", "execSync", "spawn", "spawnSync", "execFile", "child_process",
    # Go
    "exec.Command", "os/exec",
    # Rust
    "std::process::Command", "Command::new",
}

NETWORK_CALLS = {
    # Python
    "requests.get", "requests.post", "requests.put", "requests.delete", "requests.patch",
    "urllib.request", "urllib3", "aiohttp.ClientSession", "httpx.Client", "httpx.AsyncClient",
    "socket.socket", "socket.create_connection", "asyncio.open_connection",
    "websockets.connect", "grpc",
    # JS/TS
    "fetch", "axios", "got", "node-fetch", "undici",
    # Go
    "http.Get", "http.Post", "http.Client", "net.Dial", "net/http",
    # Rust
    "reqwest::", "hyper::", "ureq::",
}

EXTERNAL_APIS = {
    # SDKs that talk to external services
    "telegram", "discord", "slack", "twilio", "stripe", "sendgrid", "mailgun",
    "google.cloud", "boto3", "aws", "azure", "openai", "anthropic", "cohere",
    "twitter", "github", "gitlab", "jira", "notion",
    "anthropic.Anthropic", "openai.OpenAI",
}

FILESYSTEM_CALLS = {
    "open(", "Path(", "pathlib", "os.remove", "os.unlink", "os.rename",
    "shutil.copy", "shutil.move", "shutil.rmtree", "os.mkdir", "os.makedirs",
    "tempfile", "glob.glob", "os.listdir", "os.scandir", "os.walk",
    "json.load", "json.dump", "pickle.load", "pickle.dump",
    "csv.reader", "csv.writer", "yaml.safe_load", "toml.load",
}

DATABASE_CALLS = {
    "sqlite3", "psycopg2", "sqlalchemy", "pymongo", "redis", "pymysql",
    "asyncpg", "aiosqlite", "prisma", "django.db", "peewee",
    "mongodb", "mysql", "postgres", "clickhouse",
}

ENV_DEPENDENCIES = {
    "os.environ", "os.getenv", "dotenv", "environ.get",
}

# ── AST-based scanning (Python) ──

class BoundaryVisitor(ast.NodeVisitor):
    def __init__(self, filepath):
        self.filepath = filepath
        self.boundaries = defaultdict(list)
        self._current_func = "<module>"

    def visit_FunctionDef(self, node):
        old = self._current_func
        self._current_func = node.name
        self.generic_visit(node)
        self._current_func = old

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Call(self, node):
        self._check_call(node)
        self.generic_visit(node)

    def _check_call(self, node):
        call_str = ast.dump(node)
        line = node.lineno

        # Subprocess
        if self._matches_attr(node, "subprocess", ("run", "Popen", "call", "check_call", "check_output")):
            self.boundaries["shell"].append({
                "file": self.filepath, "line": line,
                "func": self._current_func,
                "detail": self._get_call_text(node),
                "mock_difficulty": "easy"
            })
        elif self._matches_func(node, ("system", "popen"), module="os"):
            self.boundaries["shell"].append({
                "file": self.filepath, "line": line,
                "func": self._current_func,
                "detail": self._get_call_text(node),
                "mock_difficulty": "easy"
            })

        # Network
        if self._matches_attr(node, "requests", ("get", "post", "put", "delete", "patch")):
            self.boundaries["network"].append({
                "file": self.filepath, "line": line,
                "func": self._current_func,
                "detail": self._get_call_text(node),
                "mock_difficulty": "easy"
            })
        elif self._matches_attr(node, "aiohttp", ("ClientSession",)):
            self.boundaries["network"].append({
                "file": self.filepath, "line": line,
                "func": self._current_func,
                "detail": self._get_call_text(node),
                "mock_difficulty": "medium"
            })

        # Filesystem
        if self._matches_func(node, ("open",)):
            self.boundaries["filesystem"].append({
                "file": self.filepath, "line": line,
                "func": self._current_func,
                "detail": self._get_call_text(node),
                "mock_difficulty": "easy"
            })
        elif any(x in call_str for x in ["tempfile", "glob.glob", "os.path", "pathlib"]):
            self.boundaries["filesystem"].append({
                "file": self.filepath, "line": line,
                "func": self._current_func,
                "detail": self._get_call_text(node),
                "mock_difficulty": "medium"
            })

        # Env vars
        if self._matches_attr(node, "os", ("environ", "getenv")):
            self.boundaries["env"].append({
                "file": self.filepath, "line": line,
                "func": self._current_func,
                "detail": self._get_call_text(node),
                "mock_difficulty": "trivial"
            })

    def _matches_attr(self, node, module, attrs):
        return (isinstance(node.func, ast.Attribute) and
                isinstance(node.func.value, ast.Name) and
                node.func.value.id == module and
                node.func.attr in attrs)

    def _matches_func(self, node, names, module=None):
        if isinstance(node.func, ast.Name) and node.func.id in names:
            return True
        if isinstance(node.func, ast.Attribute) and node.func.attr in names:
            if module and isinstance(node.func.value, ast.Name):
                return node.func.value.id == module
            return True
        return False

    def _get_call_text(self, node):
        """Best-effort reconstruction of the call for display"""
        if isinstance(node.func, ast.Attribute):
            prefix = node.func.value.id if isinstance(node.func.value, ast.Name) else "?"
            return f"{prefix}.{node.func.attr}(...)"
        elif isinstance(node.func, ast.Name):
            return f"{node.func.id}(...)"
        return "?"

# ── Regex-based scanning (for imports and non-Python) ──

def scan_imports(filepath):
    """Scan imports for known external API clients."""
    boundaries = defaultdict(list)
    try:
        with open(filepath) as f:
            content = f.read()
    except Exception:
        return boundaries

    for line_no, line in enumerate(content.split('\n'), 1):
        line_lower = line.lower()

        # External API imports
        for api in EXTERNAL_APIS:
            if api.lower() in line_lower and ('import' in line_lower or 'from' in line_lower):
                boundaries["external_api"].append({
                    "file": filepath, "line": line_no,
                    "detail": line.strip(),
                    "mock_difficulty": "hard"
                })

        # Database imports
        for db in DATABASE_CALLS:
            if db.lower() in line_lower and ('import' in line_lower or 'from' in line_lower):
                boundaries["database"].append({
                    "file": filepath, "line": line_no,
                    "detail": line.strip(),
                    "mock_difficulty": "hard"
                })

        # Env var access (non-AST fallback)
        for env_pat in ["os.environ[", "os.getenv(", "environ.get("]:
            if env_pat in line:
                boundaries["env"].append({
                    "file": filepath, "line": line_no,
                    "detail": line.strip(),
                    "mock_difficulty": "trivial"
                })

    return dict(boundaries)

# ── Main scanner ──

def scan_file(filepath):
    """Scan a single file for boundaries."""
    boundaries = defaultdict(list)

    # AST scan for Python
    if filepath.endswith('.py'):
        try:
            with open(filepath) as f:
                tree = ast.parse(f.read(), filename=filepath)
            visitor = BoundaryVisitor(filepath)
            visitor.visit(tree)
            for k, v in visitor.boundaries.items():
                boundaries[k].extend(v)
        except SyntaxError:
            pass

    # Import scan (all languages)
    import_boundaries = scan_imports(filepath)
    for k, v in import_boundaries.items():
        # Deduplicate by line number
        seen_lines = {b["line"] for b in boundaries[k]}
        for item in v:
            if item["line"] not in seen_lines:
                boundaries[k].append(item)

    return dict(boundaries)


def scan_directory(target_dir):
    """Scan all source files in a directory."""
    source_extensions = {'.py', '.js', '.ts', '.tsx', '.go', '.rs', '.jsx'}
    exclude_dirs = {'.git', 'node_modules', '__pycache__', '.venv', 'venv',
                    'target', '.claude', 'graphify-out', 'dist', 'build'}

    all_boundaries = defaultdict(list)
    files_scanned = 0

    for root, dirs, files in os.walk(target_dir):
        dirs[:] = [d for d in dirs if d not in exclude_dirs and not d.startswith('.')]
        for filename in files:
            ext = os.path.splitext(filename)[1]
            if ext not in source_extensions:
                continue
            filepath = os.path.join(root, filename)
            file_boundaries = scan_file(filepath)
            for k, v in file_boundaries.items():
                all_boundaries[k].extend(v)
            files_scanned += 1

    return dict(all_boundaries), files_scanned


def classify_boundaries(boundaries):
    """Classify each boundary by mock difficulty and estimate effort."""
    difficulty_order = {"trivial": 0, "easy": 1, "medium": 2, "hard": 3}

    summary = defaultdict(lambda: {"count": 0, "difficulty": "trivial", "items": []})
    for category, items in boundaries.items():
        max_diff = "trivial"
        for item in items:
            summary[category]["count"] += 1
            summary[category]["items"].append(item)
            diff = item.get("mock_difficulty", "medium")
            if difficulty_order.get(diff, 0) > difficulty_order.get(max_diff, 0):
                max_diff = diff
        summary[category]["difficulty"] = max_diff

    return dict(summary)


def estimate_mock_time(summary):
    """Estimate time to build mocks."""
    estimates = {
        "trivial": 1,   # minutes per boundary group
        "easy": 3,
        "medium": 8,
        "hard": 20,
    }
    total_min = 0
    breakdown = {}
    for category, info in summary.items():
        diff = info["difficulty"]
        mins = estimates.get(diff, 5) + info["count"] * 0.5
        breakdown[category] = round(mins, 1)
        total_min += mins
    return round(total_min, 1), breakdown


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else "."
    target = os.path.abspath(target)

    print(f"Scanning: {target}")

    if os.path.isfile(target):
        boundaries = scan_file(target)
        files = 1
    else:
        boundaries, files = scan_directory(target)

    if not boundaries:
        print(f"\n✅ No external boundaries detected in {files} files.")
        print("This code is fully self-contained — offline verification is sufficient.")
        return

    summary = classify_boundaries(boundaries)
    total_time, breakdown = estimate_mock_time(summary)

    print(f"\nScanned {files} source files — found {sum(s['count'] for s in summary.values())} boundaries "
          f"across {len(summary)} categories:\n")

    severity_order = ["env", "shell", "filesystem", "network", "database", "external_api"]
    for cat in severity_order:
        if cat not in summary:
            continue
        info = summary[cat]
        marker = {"trivial": "○", "easy": "◑", "medium": "●", "hard": "■"}.get(info["difficulty"], "?")
        print(f"  {marker} {cat}: {info['count']} calls — difficulty: {info['difficulty']}")

    print(f"\nEstimated mock-building time: {total_time} min")
    print(f"Breakdown: {json.dumps(breakdown, indent=2)}")

    # Output JSON for machine consumption
    output = {
        "target": target,
        "files_scanned": files,
        "total_boundaries": sum(s["count"] for s in summary.values()),
        "categories": summary,
        "mock_time_estimate_minutes": total_time,
        "mock_time_breakdown": breakdown,
        "needs_e2e": total_time > 0,
        "raw_boundaries": dict(boundaries),
    }
    print(f"\n── JSON Output ──")
    print(json.dumps(output, indent=2, default=str))


if __name__ == "__main__":
    main()
