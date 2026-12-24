# Rules for every contributor, human or AI

Setup, once per clone:

    python -m venv .venv
    .venv/bin/pip install -e ".[dev,obs,quality]" -c requirements/quality-constraints.txt
    .venv/bin/python scripts/quality.py install-hooks

On Windows use `.venv\Scripts\` instead of `.venv/bin/`.

Before you say that a task is done:

1. `python scripts/quality.py fix` formats, applies safe fixes and reports the rest.
2. `python scripts/quality.py` must print `OK`.
3. `pytest tests/ -q` must not fail in more tests than before your change.

When a check fails, fix the code. Do not:

- add `noqa`, `type: ignore`, `pyright: ignore`, `nosec`, `fmt: off` or similar comments;
- run `quality.py accept`, or edit `quality-baseline.json` by hand;
- loosen `[tool.*]` in `pyproject.toml`, the hooks, or the workflows;
- commit with `--no-verify`;
- delete or weaken a test to make it pass.

If you believe a rule is wrong for a case, stop and ask a maintainer. CI rejects
these changes until a human adds the label `quality-gate-approved`.

`quality-baseline.json` lists old problems. They are tied to the text of the source
line, so a line you change has to become clean. After a merge conflict in that file,
take the version of the target branch and run `python scripts/quality.py fix`.
