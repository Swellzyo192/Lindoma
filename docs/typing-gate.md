# Typing gates — staged rollout

The production signature regression check is enforced for PRs and main pushes.
It reads both source trees directly from Git, with no mutable coverage baseline.
It uses the unique merge base of the provided target and tip, rather than a
possibly divergent branch snapshot or uncommitted files. It checks new and
changed callable signatures (including async, nested declarations and methods
of new classes): explicit parameter and return annotations, excluding the
implicit `self` or `cls` receiver only. New dataclass `field()` assignments
must also be annotated. Type comments and `noqa` do not satisfy
that requirement. It rejects newly introduced explicit `Any`, lost annotations
on surviving parameters/returns and previously annotated class fields, and new
checker-suppression comments. A moved or renamed callable is treated as new;
that is conservative by design. Existing unchanged untyped signatures are
not accepted as a permanent baseline but are migrated separately. A body-only
change with the same signature remains permitted during this phase. A whole
removed function or parameter is an API change, not a missing annotation.
The AST check is not a semantic type checker and cannot resolve aliases or
inferred `Any`/`Unknown` or validate exact runtime contracts.

Example from a clone with full history:

```bash
python scripts/typing_gate.py signatures --base origin/main --head HEAD
```

The independent semantic check uses the exact Linux x86_64 checker/Node wheel
lock with hashes (`basedpyright` 1.40.3; its Node runtime 24.19.0), strict mode,
and an explicit concrete production-file scope. Install it separately from
application dependencies:

```bash
python -m pip install --only-binary=:all: --no-deps --require-hashes -r requirements/typing-linux.lock
python scripts/typing_gate.py semantic
```

`pyrightconfig.typing.json` initially includes `filter_presets.py` and
`piper_assets.py`, both verified with zero diagnostics from the actual checker.
This does **not** certify the rest of the application. An empty scope, absent
checker, malformed output, mismatched analyzed-file count, any diagnostic,
or nonzero checker result fails the check. Existing strict-scope entries cannot
be removed silently in a PR; a deliberate rename/removal needs reviewed policy
maintenance. Keep the existing Python correctness,
pytest, wheel, native release and security checks independent and strict.

## Next, staged semantic delta and expansion

1. Fix existing gaps in small modules, preserving behavior, prioritizing model
   transport, queues/concurrency, authentication/credentials, moderation and
   synthesis. Add a module to the strict scope only after the actual analyzer
   produces zero diagnostics for it with the relevant pinned dependencies.
   Do not add blanket `Any`, ignores, excludes, or a fresh permissive baseline.
2. Before widening to non-clean modules, add a separate semantic-delta job:
   obtain isolated base and tip worktrees from the same Git merge base/head as
   the signature gate, install the same pinned checker, target Python/platform,
   dependencies and reviewed configuration for both, and run basedpyright
   `--outputjson --warnings` over an identical declared file scope. Fail on
   missing imports needed for analysis, tool/parse errors, no analyzed files,
   or a missing selected file. Normalize diagnostics by repository-relative
   path, stable containing declaration, source content, diagnostic rule and
   message, preserving multiplicity; deliberately account for line shifts.
   Do not permit a new `Unknown`/`Any` diagnostic or additional diagnostic
   against the base; never mark fresh debt accepted. Report both counts and
   actual diagnostic deltas, and fail closed on ambiguous mappings. Keep the
   intermediate comparison in CI artifacts rather than a permanent baseline.
   This semantic-delta job is a planned expansion, not yet enabled.
3. As each module becomes clean, enforce zero diagnostics for it in the strict
   scope and tighten the signature check to require fully annotated bodies
   touched by subsequent changes. Expand until production is strict. Class
   variables and inferred types require semantic review, not a syntactic
   annotation quota. Test Python-version and platform-specific contracts
   (Qt, Windows APIs, optional model dependencies) in appropriate environments.

Changing quality policies, pins or scope restrictions must be a reviewed
maintainer decision. This workflow does not modify repository settings or
branch protections.
