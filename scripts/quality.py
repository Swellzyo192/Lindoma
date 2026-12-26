#!/usr/bin/env python3
"""Single entry point for every quality gate: people, any AI agent, git hooks and CI.

python scripts/quality.py                 check the whole project (default), as CI does
python scripts/quality.py fix             format, apply safe fixes, drop fixed debt, then check
python scripts/quality.py staged          check style and secrets of the staged files
python scripts/quality.py audit           look for known vulnerabilities (needs network)
python scripts/quality.py install-hooks   enable the git hooks of this clone
python scripts/quality.py accept          HUMANS ONLY: accept current findings as debt

Known debt lives in quality-baseline.json, keyed by the offending source line.
A new finding, a changed line that is still wrong or a worse metric fails.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import tokenize
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "quality-baseline.json"
SECRETS = ROOT / ".secrets.baseline"
LOCK = "requirements/portable-win.lock"
MAX_SHOWN = 60
SECRETS_MOVED = 3
SETUP_HINT = "Set up the environment as described in AGENTS.md."

METRIC = re.compile(r"\((\d+) > \d+\)")
VULTURE = re.compile(r"^(.*?):(\d+): (.*) \(\d+% confidence\)$")
SUPPRESSION = re.compile(
    r"#\s*(?:(?:ruff|flake8)\s*:\s*)?(noqa|type:\s*ignore|(?:based)?pyright:|mypy:|nosec|"
    r"ruff:|fmt:\s*(?:off|skip)|isort:|pragma:\s*(?:allowlist|no\s*cover))",
    re.IGNORECASE,
)

Counts = dict[str, int]
Debt = dict[str, Counts]


class ToolError(RuntimeError):
    """A tool crashed, so its silence must not be read as success."""


@dataclass(frozen=True)
class Finding:
    """One problem reported by one tool."""

    path: str
    line: int
    rule: str
    message: str

    def render(self) -> str:
        """Render as a clickable location."""
        return f"{self.path}:{self.line}: {self.rule} {self.message}"


def run(*command: str, ok: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess[str]:
    """Run a command in the repository root, using tools of this or the .venv interpreter."""
    folders = [Path(sys.executable).parent, ROOT / ".venv/bin", ROOT / ".venv/Scripts"]
    found = (shutil.which(command[0], path=str(folder)) for folder in folders)
    program = next((item for item in found if item), None) or shutil.which(command[0])
    if program is None:
        message = f"{command[0]} is not installed. {SETUP_HINT}"
        raise ToolError(message)
    result = subprocess.run(
        [program, *command[1:]],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode not in ok:
        message = f"{command[0]} exited with {result.returncode}\n{result.stdout}{result.stderr}"
        raise ToolError(message)
    return result


def tracked(*patterns: str) -> list[str]:
    """List existing files that git tracks or would add."""
    listing = run("git", "ls-files", "-z", "-co", "--exclude-standard", "--", *patterns).stdout
    return sorted({name for name in listing.split("\0") if name and (ROOT / name).is_file()})


def staged() -> list[str]:
    """List the files of the next commit."""
    command = ("git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z")
    return [name for name in run(*command).stdout.split("\0") if (ROOT / name).is_file()]


def relative(path: str) -> str:
    """Convert a tool's path to a repository path with forward slashes."""
    full = (ROOT / path).resolve()
    return full.relative_to(ROOT).as_posix()


def check_ruff(*paths: str) -> list[Finding]:
    """Lint."""
    output = run("ruff", "check", *(paths or ["."]), "--output-format", "json", ok=(0, 1)).stdout
    return [
        Finding(
            relative(item["filename"]),
            item["location"]["row"],
            item["code"] or "invalid-syntax",
            item["message"],
        )
        for item in json.loads(output)
    ]


def check_format(*paths: str) -> list[Finding]:
    """Find unformatted files."""
    output = run("ruff", "format", "--check", *(paths or ["."]), ok=(0, 1)).stdout
    prefix = "Would reformat: "
    names = [line[len(prefix) :] for line in output.splitlines() if line.startswith(prefix)]
    return [Finding(relative(name), 0, "format", "file is not formatted") for name in names]


def check_types() -> list[Finding]:
    """Type-check."""
    report = json.loads(run("basedpyright", "--outputjson", ok=(0, 1)).stdout)
    if not report["summary"]["filesAnalyzed"]:
        message = "basedpyright analysed no files"
        raise ToolError(message)
    return [
        Finding(
            relative(item["file"]),
            item["range"]["start"]["line"] + 1,
            item.get("rule", "syntax"),
            item["message"].splitlines()[0],
        )
        for item in report["generalDiagnostics"]
        if item["severity"] in {"error", "warning"}
    ]


def check_security() -> list[Finding]:
    """Look for insecure code outside the tests."""
    files = [name for name in tracked("*.py") if not name.startswith("tests/")]
    command = ("bandit", "-q", "-c", "pyproject.toml", "-f", "json", *files)
    report = json.loads(run(*command, ok=(0, 1)).stdout)
    if report["errors"]:
        message = f"bandit could not read: {report['errors']}"
        raise ToolError(message)
    return [
        Finding(
            relative(item["filename"]), item["line_number"], item["test_id"], item["issue_text"]
        )
        for item in report["results"]
    ]


def check_dead_code() -> list[Finding]:
    """Find unused code."""
    lines = run("vulture", *tracked("*.py"), ok=(0, 3)).stdout.splitlines()
    matches = [match for match in map(VULTURE.match, lines) if match]
    return [Finding(relative(m[1]), int(m[2]), "dead-code", m[3]) for m in matches]


def check_suppressions(*paths: str) -> list[Finding]:
    """Report every comment that silences a checker."""
    findings: list[Finding] = []
    for name in paths or tracked("*.py"):
        source = (ROOT / name).read_text(encoding="utf-8")
        try:
            tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
        except (tokenize.TokenError, SyntaxError):
            continue  # Ruff reports the syntax error itself.
        for token in tokens:
            if token.type == tokenize.COMMENT and SUPPRESSION.search(token.string):
                text = f"silences a checker: {token.string}"
                findings.append(Finding(name, token.start[0], "suppression", text))
    return findings


def update_secrets() -> list[Finding]:
    """Look for new secrets; the baseline gets the new line numbers of the known ones."""
    return scan_secrets(SECRETS, tracked())


def check_secrets(*paths: str) -> list[Finding]:
    """Look for new secrets without touching the committed baseline."""
    with tempfile.TemporaryDirectory() as folder:
        return scan_secrets(Path(shutil.copy(SECRETS, folder)), paths)


def scan_secrets(baseline: Path, paths: Iterable[str]) -> list[Finding]:
    """Report secrets that the baseline does not list."""
    files = [name for name in paths if name != SECRETS.name]
    command = ("detect-secrets-hook", "--json", "--baseline", str(baseline), *files)
    result = run(*command, ok=(0, 1, SECRETS_MOVED))
    if result.returncode != 1:
        return []
    report = json.loads(result.stdout)
    return [
        Finding(relative(name), item["line_number"], "secret", item["type"])
        for name, items in report["results"].items()
        for item in items
    ]


# Without secrets: CI scans them in a separate workflow.
CHECKS: dict[str, Callable[[], list[Finding]]] = {
    "ruff": check_ruff,
    "format": check_format,
    "types": check_types,
    "security": check_security,
    "dead-code": check_dead_code,
    "suppressions": check_suppressions,
}
NEVER_ACCEPTED = {"invalid-syntax", "syntax", "secret", "format"}


def collect(*extra: Callable[[], list[Finding]]) -> list[Finding]:
    """Run every check in parallel."""
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(check) for check in (*extra, *CHECKS.values())]
        return [finding for future in futures for finding in future.result()]


def fingerprints(findings: Iterable[Finding]) -> dict[tuple[str, str], list[Finding]]:
    """Group findings by file and by rule plus the text of the source line."""
    sources: dict[str, list[str]] = {}
    groups: dict[tuple[str, str], list[Finding]] = defaultdict(list)
    for item in findings:
        if item.path not in sources:
            text = (ROOT / item.path).read_text(encoding="utf-8", errors="replace")
            sources[item.path] = text.splitlines()
        lines = sources[item.path]
        text = lines[item.line - 1].strip() if 0 < item.line <= len(lines) else ""
        digest = hashlib.sha256(text.encode()).hexdigest()[:12]
        groups[item.path, f"{item.rule}:{digest}"].append(item)
    return groups


def weight(findings: list[Finding]) -> int:
    """Measure a group: the metric of size and complexity rules, otherwise the count."""
    metrics = [int(match[1]) for item in findings if (match := METRIC.search(item.message))]
    return sum(metrics) if metrics else len(findings)


def load() -> Debt:
    """Read the accepted debt."""
    if not BASELINE.exists():
        return {}
    return cast("Debt", json.loads(BASELINE.read_text(encoding="utf-8")))


def save(debt: Debt) -> None:
    """Write the accepted debt in a stable order."""
    text = json.dumps(debt, indent=0, sort_keys=True, ensure_ascii=False)
    BASELINE.write_text(text + "\n", encoding="utf-8", newline="\n")


def compare(findings: list[Finding]) -> tuple[list[Finding], Debt]:
    """Return findings beyond the accepted debt, and the debt that still exists."""
    accepted = load()
    new: list[Finding] = []
    remaining: Debt = defaultdict(dict)
    for (path, key), items in fingerprints(findings).items():
        allowed = accepted.get(path, {}).get(key, 0)
        if weight(items) > allowed or items[0].rule in NEVER_ACCEPTED:
            new.extend(items)
        if allowed:
            remaining[path][key] = min(allowed, weight(items))
    return new, dict(remaining)


def report(new: list[Finding]) -> None:
    """Print new findings."""
    for item in sorted(new, key=lambda entry: (entry.path, entry.line))[:MAX_SHOWN]:
        print(item.render())
    if len(new) > MAX_SHOWN:
        print(f"... and {len(new) - MAX_SHOWN} more")
    if any(item.rule == "reportMissingImports" for item in new):
        print(f"\nUnresolved imports: is a package missing? {SETUP_HINT}")
    print(f"\nFAILED: {len(new)} new problem(s). Fix the code; do not silence the checker.")


def command_check() -> int:
    """Fail on new problems and on debt that was fixed but is still listed."""
    new, remaining = compare(collect())
    if new:
        report(new)
        return 1
    if remaining != load():
        print("FAILED: fixed debt is still listed. Run: python scripts/quality.py fix")
        return 1
    print("OK: no new problems")
    return 0


def command_staged() -> int:
    """Check only the files of the next commit; the pull request checks everything."""
    files = staged()
    python = [name for name in files if name.endswith(".py")]
    findings = check_secrets(*files)
    if python:
        for check in (check_ruff, check_format, check_suppressions):
            findings += check(*python)
    new, _ = compare(findings)
    if new:
        report(new)
    return int(bool(new))


def command_fix() -> int:
    """Format, apply safe fixes and shrink the baseline; it never grows here."""
    run("ruff", "check", ".", "--fix", "--quiet", ok=(0, 1))
    run("ruff", "format", ".", "--quiet")
    new, remaining = compare(collect(update_secrets))
    save(remaining)
    if new:
        report(new)
        return 1
    print("OK: no new problems")
    return 0


def command_accept() -> int:
    """Record all current findings as debt."""
    debt: Debt = defaultdict(dict)
    blocked: list[Finding] = []
    for (path, key), items in fingerprints(collect()).items():
        if items[0].rule in NEVER_ACCEPTED:
            blocked.extend(items)
        else:
            debt[path][key] = weight(items)
    if blocked:
        report(blocked)
        return 1
    save(dict(debt))
    print(f"Accepted {sum(map(len, debt.values()))} entries in {BASELINE.name}")
    return 0


def command_audit() -> int:
    """Check the installed and the locked dependencies for known vulnerabilities."""
    locked = ("pip-audit", "-r", LOCK, "--require-hashes", "--disable-pip")
    failed = False
    for command in (("pip-audit", "--skip-editable"), locked):
        result = run(*command, ok=(0, 1))
        print(result.stdout + result.stderr)
        failed = failed or result.returncode != 0
    return int(failed)


def command_install_hooks() -> int:
    """Point git at the versioned hooks."""
    run("git", "config", "core.hooksPath", ".githooks")
    print("Git hooks enabled")
    return 0


COMMANDS: dict[str, Callable[[], int]] = {
    "check": command_check,
    "fix": command_fix,
    "staged": command_staged,
    "audit": command_audit,
    "accept": command_accept,
    "install-hooks": command_install_hooks,
}


def main() -> int:
    """Parse the command line and run one command."""
    summary: Any = __doc__
    parser = argparse.ArgumentParser(
        description=summary, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("command", nargs="?", default="check", choices=COMMANDS)
    try:
        return COMMANDS[parser.parse_args().command]()
    except ToolError as error:
        print(f"FAILED: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
