#!/usr/bin/env python3
"""Fail on new typing debt using the Git merge base; run the explicit strict scope."""
from __future__ import annotations

import argparse
import ast
import io
import json
import re
import shutil
import subprocess
import sys
import tokenize
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
PRODUCTION = 'src/lindoma'
PROJECT = 'pyrightconfig.typing.json'
_RETURN = '<return>'
# Directives, not arbitrary comment text or strings. Existing unchanged debt can
# remain until its module is migrated; no new suppressions enter production.
_SUPPRESS = re.compile(r'^#\s*(?:noqa\b|type\s*:\s*ignore\b|(?:based)?pyright\s*:)', re.I)


class GateError(RuntimeError):
    """The check could not establish a result; never treat it as a pass."""


@dataclass(frozen=True)
class Signature:
    line: int
    shape: str
    annotations: dict[str, ast.expr | None]
    required: frozenset[str]


@dataclass(frozen=True)
class ClassFields:
    line: int
    names: dict[str, bool]
    untyped_dataclass_fields: frozenset[str]


class Collector(ast.NodeVisitor):
    """Collect lexical names, retaining duplicate/overloaded declarations."""

    def __init__(self) -> None:
        self.scopes: list[tuple[str, str]] = []
        self.occurrences: Counter[tuple[str, str]] = Counter()
        self.signatures: dict[str, Signature] = {}
        self.fields: dict[str, ClassFields] = {}

    def _key(self, name: str, kind: str) -> str:
        qualified = f'{self.scopes[-1][0]}.{name}' if self.scopes else name
        self.occurrences[kind, qualified] += 1
        count = self.occurrences[kind, qualified]
        return qualified if count == 1 else f'{qualified}#{count}'

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        key = self._key(node.name, 'class')
        fields: dict[str, bool] = {}
        untyped_dataclass_fields: set[str] = set()
        is_dataclass = any(_decorator_name(decorator) == 'dataclass' for decorator in node.decorator_list)
        for statement in node.body:
            if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
                fields[statement.target.id] = True
            elif isinstance(statement, ast.Assign):
                for target in statement.targets:
                    if isinstance(target, ast.Name):
                        fields.setdefault(target.id, False)
                        if is_dataclass and isinstance(statement.value, ast.Call) and _decorator_name(statement.value.func) == 'field':
                            untyped_dataclass_fields.add(target.id)
        self.fields[key] = ClassFields(node.lineno, fields, frozenset(
            name for name in untyped_dataclass_fields if not fields[name]))
        self.scopes.append((key, 'class'))
        self.generic_visit(node)
        self.scopes.pop()

    def _function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        # Distinguish functions declared inside classes from local functions.
        key = self._key(node.name, 'function')
        positional = [*node.args.posonlyargs, *node.args.args]
        args = [*positional, *node.args.kwonlyargs]
        if node.args.vararg:
            args.append(node.args.vararg)
        if node.args.kwarg:
            args.append(node.args.kwarg)
        annotations = {arg.arg: arg.annotation for arg in args}
        annotations[_RETURN] = node.returns
        required = set(annotations)
        static = any(_decorator_name(decorator) == 'staticmethod' for decorator in node.decorator_list)
        if self.scopes and self.scopes[-1][1] == 'class' and not static and positional:
            receiver = positional[0].arg
            if receiver in ('self', 'cls'):
                required.remove(receiver)
        # A change in defaults, ordering, decorator, async or type parameter is
        # a signature change, even if it leaves parameter names unchanged.
        shape = repr((
            type(node).__name__, ast.dump(node.args),
            ast.dump(node.returns) if node.returns is not None else None,
            tuple(ast.dump(decorator) for decorator in node.decorator_list),
            tuple(ast.dump(param) for param in getattr(node, 'type_params', ())),
        ))
        self.signatures[key] = Signature(node.lineno, shape, annotations, frozenset(required))
        self.scopes.append((key, 'function'))
        self.generic_visit(node)
        self.scopes.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._function(node)


def _decorator_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Call):
        return _decorator_name(node.func)
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(['git', '-C', str(repo), *args], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding='utf-8', check=False)
    if result.returncode:
        raise GateError(f'Git {args[0]} failed: {result.stderr.strip()}')
    return result.stdout


def _commit(repo: Path, ref: str) -> str:
    return _git(repo, 'rev-parse', '--verify', '--end-of-options', f'{ref}^{{commit}}').strip()


def _python_tree(repo: Path, commit: str) -> dict[str, str]:
    files: dict[str, str] = {}
    for row in _git(repo, 'ls-tree', '-r', '-z', commit, '--', PRODUCTION).split('\0'):
        if not row:
            continue
        meta, name = row.split('\t', 1)
        mode, kind, oid = meta.split()
        if name.endswith('.py'):
            if kind != 'blob' or mode not in ('100644', '100755'):
                raise GateError(f'Not a regular production Python file: {name}')
            files[name] = oid
    if not files:
        raise GateError(f'No production Python files in {commit}')
    return files


def _parse(path: str, source: str) -> Collector:
    result = Collector()
    try:
        result.visit(ast.parse(source, filename=path, type_comments=True))
    except (SyntaxError, ValueError) as exc:
        raise GateError(f'Cannot parse {path}: {exc}') from exc
    return result


def _explicit_any(annotation: ast.expr | None) -> bool:
    if annotation is None:
        return False
    tree: ast.AST = annotation
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        try:
            tree = ast.parse(annotation.value, mode='eval')
        except SyntaxError:
            return False
    return any(isinstance(node, ast.Name) and node.id == 'Any'
               or isinstance(node, ast.Attribute) and node.attr == 'Any' for node in ast.walk(tree))


def _suppressions(source: str) -> dict[str, list[int]]:
    findings: dict[str, list[int]] = {}
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT and _SUPPRESS.match(token.string):
            # Adding lines around an old directive is not a new directive.
            directive = token.string.strip()
            if directive.casefold() == '# pyright: strict' or directive.casefold() == '# basedpyright: strict':
                continue
            # Preserve the source-line context as well as directive text, so
            # moving an old suppression onto new code does not buy exemption.
            key = token.line.strip()
            findings.setdefault(key, []).append(token.start[0])
    return findings


def check_file(path: str, old_source: str, new_source: str) -> list[str]:
    old, new = _parse(path, old_source), _parse(path, new_source)
    findings: list[str] = []
    for key, current in new.signatures.items():
        previous = old.signatures.get(key)
        if previous is not None and current.shape == previous.shape:
            continue  # unchanged signature debt is migrated separately
        kind = 'new' if previous is None else 'changed'
        missing = sorted(name for name in current.required if current.annotations[name] is None)
        if missing:
            findings.append(f'{path}:{current.line}: {kind} {key}: missing annotations: {", ".join(missing)}')
        any_added = sorted(name for name, value in current.annotations.items()
                           if _explicit_any(value) and (previous is None or
                              not _explicit_any(previous.annotations.get(name))))
        if any_added:
            findings.append(f'{path}:{current.line}: {kind} {key}: new explicit Any: {", ".join(any_added)}')
        if previous is not None:
            lost = sorted(name for name, value in previous.annotations.items()
                          if value is not None and name in current.annotations
                          and current.annotations[name] is None)
            if lost:
                findings.append(f'{path}:{current.line}: {key}: removed annotations: {", ".join(lost)}')
    for key, current_fields in new.fields.items():
        previous_fields = old.fields.get(key)
        old_untyped = previous_fields.untyped_dataclass_fields if previous_fields else frozenset()
        added_untyped = sorted(current_fields.untyped_dataclass_fields - old_untyped)
        if added_untyped:
            findings.append(f'{path}:{current_fields.line}: {key}: dataclass field() missing annotations: {", ".join(added_untyped)}')
        if previous_fields is None:
            continue
        lost_fields = sorted(name for name, annotated in previous_fields.names.items()
                             if annotated and current_fields.names.get(name) is False)
        if lost_fields:
            findings.append(f'{path}:{current_fields.line}: {key}: removed class-field annotations: {", ".join(lost_fields)}')
    previous_suppressions, new_suppressions = _suppressions(old_source), _suppressions(new_source)
    for directive, lines in new_suppressions.items():
        old_count = len(previous_suppressions.get(directive, []))
        for line in lines[old_count:]:
            findings.append(f'{path}:{line}: new checker suppression on: {directive}')
    return findings


def _project_at(repo: Path, commit: str) -> object | None:
    listing = _git(repo, 'ls-tree', '-z', commit, '--', PROJECT)
    if not listing:
        return None
    meta, name = listing.rstrip('\0').split('\t', 1)
    mode, kind, oid = meta.split()
    if name != PROJECT or kind != 'blob' or mode not in ('100644', '100755'):
        raise GateError('Semantic project config must be a regular tracked file')
    return json.loads(_git(repo, 'cat-file', 'blob', oid))


def _scope_regressions(repo: Path, base: str, head: str) -> list[str]:
    previous, current = _project_at(repo, base), _project_at(repo, head)
    if previous is None:
        return []
    if not isinstance(previous, dict) or not isinstance(previous.get('include'), list):
        raise GateError('Invalid semantic scope in the merge base')
    if not isinstance(current, dict) or not isinstance(current.get('include'), list):
        return ['Semantic strict project was removed or its scope is invalid']
    # Expansion is monotonic. A deliberate removal/rename needs an explicit
    # maintainer-reviewed gate change, not silent scope reduction in a PR.
    removed = sorted(set(previous['include']) - set(current['include']))
    return [f'Semantic strict scope removed: {name}' for name in removed]


def compare_signatures(repo: Path, base: str, head: str) -> tuple[str, str, int, list[str]]:
    base_commit, head_commit = _commit(repo, base), _commit(repo, head)
    bases = _git(repo, 'merge-base', '--all', base_commit, head_commit).splitlines()
    if len(bases) != 1:
        raise GateError('A unique Git merge base is required; fetch full history and resolve ambiguity')
    merge_base = bases[0]
    previous, current = _python_tree(repo, merge_base), _python_tree(repo, head_commit)
    changed = sorted(name for name, oid in current.items() if previous.get(name) != oid)
    findings = _scope_regressions(repo, merge_base, head_commit)
    for name in changed:
        old_source = _git(repo, 'cat-file', 'blob', previous[name]) if name in previous else ''
        new_source = _git(repo, 'cat-file', 'blob', current[name])
        findings.extend(check_file(name, old_source, new_source))
    return merge_base, head_commit, len(changed), findings


def _strict_files(repo: Path, project: Path) -> list[str]:
    config = json.loads(project.read_text(encoding='utf-8'))
    if not isinstance(config, dict):
        raise GateError('Semantic configuration must be a JSON object')
    expected = {
        'typeCheckingMode': 'strict', 'pythonVersion': '3.11', 'pythonPlatform': 'Linux',
        'enableTypeIgnoreComments': False, 'reportIgnoreCommentWithoutRule': 'error',
        'reportImplicitOverride': 'error', 'reportUnnecessaryTypeIgnoreComment': 'error',
        'reportUnreachable': 'error',
    }
    if any(config.get(key) != value for key, value in expected.items()):
        raise GateError('Semantic scope must retain the pinned strict checking policy')
    if set(config) != set(expected) | {'include'}:
        raise GateError('Semantic strict scope must not hide files or override strictness')
    includes = config.get('include')
    if not isinstance(includes, list) or not includes:
        raise GateError('Semantic strict scope is empty')
    for name in includes:
        if (not isinstance(name, str) or not name.startswith(PRODUCTION + '/')
                or not name.endswith('.py') or '..' in PurePosixPath(name).parts
                or not (repo / name).is_file() or (repo / name).is_symlink()
                or not (repo / name).resolve().is_relative_to((repo / PRODUCTION).resolve())):
            raise GateError('Semantic scope must list existing concrete production Python files')
    if len(set(includes)) != len(includes):
        raise GateError('Semantic scope contains duplicate files')
    return includes


def semantic_check(repo: Path, project: Path) -> int:
    files = _strict_files(repo, project)
    program = shutil.which('basedpyright', path=str(Path(sys.executable).parent)) or shutil.which('basedpyright')
    if program is None:
        raise GateError('basedpyright is missing; install requirements/typing-linux.lock')
    # Analyze the same interpreter that installed the locked checker dependencies,
    # not an ambient Python resolved through PATH.
    command = [program, '--pythonpath', sys.executable, '--project', str(project),
               '--outputjson', '--warnings']
    result = subprocess.run(command, cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            encoding='utf-8', text=True, check=False)
    if result.returncode not in (0, 1):
        raise GateError(f'basedpyright exited {result.returncode}: {result.stderr.strip()}')
    try:
        report = json.loads(result.stdout)
        summary = report['summary']
        diagnostics = report['generalDiagnostics']
        if summary['filesAnalyzed'] != len(files):
            raise GateError(f'basedpyright analyzed {summary["filesAnalyzed"]} files; expected {len(files)}')
        if not isinstance(diagnostics, list):
            raise GateError('Invalid basedpyright diagnostics')
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise GateError('Invalid basedpyright JSON output') from exc
    # Do not assume every diagnostic has a range (some are file-level).
    for diagnostic in diagnostics:
        span = diagnostic.get('range')
        place = span.get('start', {}) if isinstance(span, dict) else {}
        line = place.get('line', -1) + 1
        print(f'{diagnostic.get("file", "<unknown>")}:{line}: {diagnostic.get("rule", "diagnostic")} '
              f'{diagnostic.get("message", "")}')
    print(f'Strict semantic scope: {summary["filesAnalyzed"]} files, '
          f'{summary["errorCount"]} errors, {summary["warningCount"]} warnings, '
          f'{summary["informationCount"]} information')
    return int(bool(result.returncode or diagnostics or any(summary[field] for field in
        ('errorCount', 'warningCount', 'informationCount'))))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=ROOT, help='Git checkout root')
    commands = parser.add_subparsers(dest='command', required=True)
    signatures = commands.add_parser('signatures')
    signatures.add_argument('--base', required=True, help='Target/base commit; compared from merge base')
    signatures.add_argument('--head', default='HEAD', help='Tip commit to check')
    semantic = commands.add_parser('semantic')
    semantic.add_argument('--project', type=Path, default=Path(PROJECT))
    args = parser.parse_args()
    repo = args.repo.resolve()
    try:
        if args.command == 'semantic':
            project = (repo / args.project).resolve()
            if project.parent != repo:
                raise GateError('Semantic project config must be in the checkout root')
            return semantic_check(repo, project)
        base, head, count, findings = compare_signatures(repo, args.base, args.head)
        print(f'Signature gate: {base[:12]}..{head[:12]}, {count} changed production Python files')
        for finding in findings:
            print(finding)
        if findings:
            print(f'FAIL: {len(findings)} typing regression(s)')
            return 1
        print('OK: no new signature debt or checker suppressions')
        return 0
    except (GateError, OSError, ValueError, UnicodeError, tokenize.TokenError) as exc:
        print(f'Typing gate could not complete: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
