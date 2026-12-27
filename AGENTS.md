# Rules for every contributor, human or AI

Setup, once per clone:

    python -m venv .venv
    .venv/bin/pip install -e ".[dev,obs,quality]" -c requirements/quality-constraints.txt
    .venv/bin/python scripts/quality.py install-hooks

On Windows use `.venv\Scripts\` instead of `.venv/bin/`.

How to write code:

- The simplest code that solves a problem present now. No options, layers or patterns
  for a future need.
- Reuse an existing function or component before adding one. The same logic lives in one place.
- One responsibility per module. Add to the module that owns it, not to the largest file.
- No odd constructs, such as a regex where a string method does the job. Code that needs
  a comment to be understood has to be rewritten first.
- A comment gives a reason or a constraint that the code does not show, in as few words
  as possible. Otherwise delete it.
- Port the behaviour and the tests of another branch, not its files over ours.

Commits and pull requests:

- One topic each. Dry text: what changed, with numbers as before -> after.
- No obvious remarks and no mention of AI tools.
- Never force-push `main` or replace its tree. Conflicts are resolved in the branch.

Before you say that a task is done:

1. `python scripts/quality.py fix` formats, applies safe fixes, checks and must print `OK`.
2. The tests of the changed modules must pass.

The commit hook checks only the style and secrets of the staged files. The pull request
runs the full checks and all tests once; do not repeat them locally.

When a check fails, fix the code. Do not:

- add `noqa`, `type: ignore`, `pyright: ignore`, `nosec`, `fmt: off` or similar comments;
- run `quality.py accept`, or edit `quality-baseline.json` by hand;
- loosen `[tool.*]` in `pyproject.toml`, the hooks, or the workflows;
- commit with `--no-verify`;
- delete or weaken a test to make it pass.

If you believe a rule is wrong for a case, stop and ask a maintainer. Changes to
the files in `.github/CODEOWNERS` need an approval of the owner.

`quality-baseline.json` lists old problems. They are tied to the text of the source
line, so a line you change has to become clean. After a merge conflict in that file,
take the version of the target branch and run `python scripts/quality.py fix`.
