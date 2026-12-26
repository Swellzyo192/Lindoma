"""Exercise the CI entry point against committed production code, not local text."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

GATE = Path(__file__).resolve().parents[1] / 'scripts/typing_gate.py'
SOURCE = 'src/lindoma/example.py'
BASEDPYRIGHT = (shutil.which('basedpyright', path=str(Path(sys.executable).parent))
               or shutil.which('basedpyright'))


class TypingGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.email', 'typing-gate@example.invalid')
        self.git('config', 'user.name', 'Typing Gate Fixture')
        self.base = self.commit('def inherited(value):\n    return value\n')

    def git(self, *args: str) -> str:
        return subprocess.check_output(['git', '-C', str(self.repo), *args], text=True,
                                       stderr=subprocess.STDOUT).strip()

    def write(self, text: str, name: str = SOURCE) -> None:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def commit(self, text: str, name: str = SOURCE) -> str:
        self.write(text, name)
        self.git('add', '--', name)
        self.git('commit', '-qm', 'Fixture')
        return self.git('rev-parse', 'HEAD')

    def invoke(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(GATE), '--repo', str(self.repo), *args],
                              capture_output=True, text=True, timeout=30, check=False)

    def signatures(self, base: str | None = None) -> subprocess.CompletedProcess[str]:
        return self.invoke('signatures', '--base', base or self.base, '--head', 'HEAD')

    def assert_rejected(self, text: str, *messages: str) -> None:
        self.commit(text)
        result = self.signatures()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        for message in messages:
            self.assertIn(message, result.stdout)

    def test_existing_untyped_body_change_is_staged_debt(self) -> None:
        self.commit('def inherited(value):\n    return str(value)\n')
        self.assertEqual(self.signatures().returncode, 0)

    def test_new_methods_and_positional_variadic_keyword_return_types(self) -> None:
        self.commit('''def inherited(value):
    return value

class New:
    def __init__(self) -> None:
        pass

    @classmethod
    async def factory(cls, n: int, /, *args: str, ready: bool = True, **kw: int) -> int:
        return n

    @staticmethod
    def echo(value: str) -> str:
        return value
''')
        self.assertEqual(self.signatures().returncode, 0)

    def test_new_untyped_function_and_async_nested_method(self) -> None:
        self.assert_rejected('''def inherited(value):
    return value

def added(arg):
    return arg

class New:
    async def outer(self, limit: int) -> int:
        def nested(value):
            return value
        return nested(limit)
''', 'new added: missing annotations: <return>, arg',
            'new New.outer.nested: missing annotations: <return>, value')

    def test_static_self_is_not_an_implicit_receiver(self) -> None:
        self.assert_rejected('''class New:
    @staticmethod
    def work(self) -> int:
        return 1
''', 'new New.work: missing annotations: self')

    def test_changed_signature_cannot_retain_an_old_missing_type(self) -> None:
        self.assert_rejected('def inherited(value, *, count: int = 0):\n    return value\n',
                             'changed inherited: missing annotations: <return>, value')

    def test_live_annotation_removal_and_class_field_removal(self) -> None:
        self.base = self.commit('''class Model:
    amount: int = 0
    def apply(self, n: int) -> int:
        return n
''')
        self.assert_rejected('''class Model:
    amount = 0
    def apply(self, n):
        return n
''', 'Model.apply: removed annotations: <return>, n',
            'Model: removed class-field annotations: amount')

    def test_new_explicit_any_is_not_an_annotation_fix(self) -> None:
        self.assert_rejected('''from typing import Any

def inherited(value: list[Any]) -> "Any":
    return value
''', 'changed inherited: new explicit Any: <return>, value')

    def test_suppressions_do_not_bypass_signature_gate(self) -> None:
        self.assert_rejected('''# pyright: basic

def inherited(value, new):  # noqa: ANN001
    return value  # type: ignore[return-value]
''', 'changed inherited: missing annotations:', 'new checker suppression on: # pyright: basic',
            '# noqa: ANN001', '# type: ignore[return-value]')

    def test_old_suppression_cannot_be_moved_to_new_code(self) -> None:
        self.base = self.commit('def inherited(value):  # noqa: ANN001\n    return value\n')
        self.assert_rejected('def inherited(value):\n    return value  # noqa: ANN001\n',
                             'new checker suppression on: return value  # noqa')

    def test_new_dataclass_explicit_field_requires_annotation(self) -> None:
        self.assert_rejected('from dataclasses import dataclass, field\n@dataclass\nclass New:\n    items = field(default_factory=list)\n',
                             'New: dataclass field() missing annotations: items')

    def test_previous_directive_and_comment_like_string_do_not_trigger(self) -> None:
        self.base = self.commit('def inherited(value):  # noqa: ANN001\n    return value\n')
        self.commit('''# Important explanatory comment.

def inherited(value):  # noqa: ANN001
    return value

def typed() -> str:
    return "# pyright: ignore"
''')
        self.assertEqual(self.signatures().returncode, 0)

    def test_overload_implementation_and_duplicate_method_are_checked(self) -> None:
        self.assert_rejected('''class New:
    def action(self, n: int) -> int:
        return n
    def action(self, n):
        return n
''', 'new New.action#2: missing annotations: <return>, n')

    def test_committed_tree_not_working_copy(self) -> None:
        self.commit('def ready(value: str) -> str:\n    return value\n')
        self.write('def missing(value):\n    return value\n')
        self.assertEqual(self.signatures().returncode, 0)

    def test_git_merge_base_not_target_tip(self) -> None:
        self.git('checkout', '-qb', 'feature', self.base)
        self.commit('def extra(n: int) -> int:\n    return n\n', 'src/lindoma/extra.py')
        self.git('checkout', '-q', 'main')
        target = self.commit('def target_only(arg):\n    return arg\n')
        self.git('checkout', '-q', 'feature')
        result = self.signatures(target)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(self.base[:12], result.stdout)
        self.assertIn('1 changed production Python files', result.stdout)

    def test_missing_ref_fails_closed(self) -> None:
        result = self.signatures('unknown-base')
        self.assertEqual(result.returncode, 2)
        self.assertIn('Git rev-parse failed', result.stderr)

    def config(self, include: list[str]) -> dict[str, object]:
        return {'include': include, 'typeCheckingMode': 'strict', 'pythonVersion': '3.11',
                'pythonPlatform': 'Linux', 'enableTypeIgnoreComments': False,
                'reportIgnoreCommentWithoutRule': 'error', 'reportImplicitOverride': 'error',
                'reportUnnecessaryTypeIgnoreComment': 'error', 'reportUnreachable': 'error'}

    def test_strict_scope_cannot_shrink_in_git(self) -> None:
        self.base = self.commit(json.dumps(self.config([SOURCE, 'src/lindoma/other.py'])), 'pyrightconfig.typing.json')
        self.commit(json.dumps(self.config([SOURCE])), 'pyrightconfig.typing.json')
        result = self.signatures()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('Semantic strict scope removed: src/lindoma/other.py', result.stdout)

    def test_empty_semantic_scope_fails_closed(self) -> None:
        self.write(json.dumps(self.config([])), 'pyrightconfig.typing.json')
        result = self.invoke('semantic')
        self.assertEqual(result.returncode, 2)
        self.assertIn('Semantic strict scope is empty', result.stderr)

    @unittest.skipUnless(BASEDPYRIGHT, 'Install the pinned typing-linux.lock to run actual checker fixtures')
    def test_actual_semantic_check_rejects_wrong_return_type(self) -> None:
        config = self.config([SOURCE])
        self.write(json.dumps(config), 'pyrightconfig.typing.json')
        self.write('def correct() -> str:\n    return "ok"\n')
        valid = self.invoke('semantic')
        self.assertEqual(valid.returncode, 0, valid.stdout + valid.stderr)
        self.assertIn('1 files, 0 errors', valid.stdout)
        self.write('def incorrect() -> str:\n    return 17\n')
        invalid = self.invoke('semantic')
        self.assertEqual(invalid.returncode, 1, invalid.stdout + invalid.stderr)
        self.assertIn('reportReturnType', invalid.stdout)


if __name__ == '__main__':
    unittest.main()
