# Rules for every contributor, human or AI

Setup, once per clone:

    python -m venv .venv
    .venv/bin/pip install -e ".[dev,obs,quality]" -c requirements/quality-constraints.txt
    .venv/bin/python scripts/quality.py install-hooks

On Windows use `.venv\Scripts\` instead of `.venv/bin/`.

How to write code:

- Read [specs/](specs/README.md) before changing `src/`.
- Planned is not a permission to build. Start only when the issue has "agreed" from the other
  maintainer. Code in an experimental branch is not agreed either: do not copy it without that word.
- Build only what was agreed. Another idea goes to the final message, not to the code.
- If the code does not meet a rule or a criterion of `specs/`, fix the code or ask. Do not change
  the text to fit the code.
- The simplest code that solves a problem present now. No options, layers or patterns
  for a future need.
- Reuse an existing function or component before adding one. The same logic lives in one place.
- One responsibility per module. Add to the module that owns it, not to the largest file.
- No odd constructs, such as a regex where a string method does the job. Code that needs
  a comment to be understood has to be rewritten first.
- A comment gives a reason or a constraint that the code does not show, in as few words
  as possible. Otherwise delete it.
- Port the behaviour and the tests of another branch, not its files over ours.

Where code goes:

- `chat`, `core`, `tts` and `voices` do not import `ui` or PyQt6. Broken: `core/app.py`.
- `core/runtime.py` connects the steps. Rules about text are in `core/message_filters.py` and
  `core/speech_text.py`.
- What an engine can do is described in `voices/engines.py`, not by checks of voice names. Broken:
  `core/stress.py`, `core/server.py`. An engine turns text into a WAV and does nothing else.
- `core` reads, checks and applies settings through `core/settings_store.py`, `ui` only edits them.

Commits and pull requests:

- One topic each. Dry text: what changed, with numbers as before -> after.
- No obvious remarks and no mention of AI tools.
- Branch from a fresh `main`, merge with a merge commit, then delete the branch.
- Never force-push `main` or replace its tree. Conflicts are resolved in the branch.
- A change the user can see gets a line in `CHANGELOG.md` under `[Unreleased]`.

Before you say that a task is done:

1. `python scripts/quality.py fix` formats, applies safe fixes, checks and must print `OK`.
2. The tests of the changed modules must pass.
3. The rules and criteria of [specs/](specs/README.md) hold, except those marked Broken or
   Planned. Name the Manual rows that the change needs.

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

Versions:

- `0.5.4` is for fixes, `0.6.0` for new features.
- The version is in `pyproject.toml` and `src/lindoma/__init__.py`. Change both.

| | Version in the code | Tag | CI creates |
|---|---|---|---|
| Candidate | `0.5.4rc1` | `v0.5.4-rc1` | a public prerelease |
| Final | `0.5.4` | `v0.5.4` | a draft |

Releases are tagged on `main`, by a maintainer:

1. Candidate: a pull request sets the version `0.5.4rc1`. After the merge:

       git switch main && git pull --ff-only
       git tag v0.5.4-rc1 && git push origin v0.5.4-rc1

2. Test the ZIP on Windows by [the checklist](docs/release-checklist.md), outside `Temp`,
   because Windows deletes files there. An error is fixed in a pull request and needs `rc2`.
3. Final: a pull request sets the version `0.5.4` and moves the notes from `[Unreleased]`
   to `## [0.5.4] - YYYY-MM-DD`. Nothing else changes after the last candidate. After the
   merge, tag `v0.5.4` the same way.
4. Check the SHA-256 of the ZIP in the draft, start it, then publish:

       gh release edit v0.5.4 --draft=false --latest

Never move or reuse a pushed tag, or replace the files of a published release: take the next
number. Between the first candidate and the final, `main` takes only fixes for that release.
