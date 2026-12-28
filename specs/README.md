# Specifications

What Lindoma must do for a streamer and what must stay true. Read it before a review and before
writing code. This page is the way from an idea to code, the review and the marks.

| File | Question it answers |
|---|---|
| [product.md](product.md) | Who is it for, what is in and out, which stories, how to check them |
| [message.md](message.md) | What happens to a message from the chat to the sound, and the numbered rules |
| [decisions.md](decisions.md) | What was decided, why, and when to reconsider it |

## From an idea to code

1. **Issue.** The story ("As a streamer, I want ..., so that ...") and one or two criteria that a
   person can answer with yes or no. No solution yet.
2. **Agreement.** The maintainer who is not the author writes "agreed" and the smallest solution in
   the issue. No code before that, also not in an experimental branch. The text of the issue itself
   is only a proposal.
3. **Scope.** If a line of the scope or the decisions changes, or a rule or a criterion changes its
   meaning, the maintainer who is not the author agrees to it too.
4. **Pull request.** One story: the code, the tests and the changed lines of the specification.

A fix starts at step 4 and names what it restores, or what the user sees wrong now. A refactoring,
a test, a build or a documentation change needs no story: it names the present problem it removes
and changes nothing the user sees.

Work goes back to step 2 when it needs a setting, a mode, a dependency, a tool or a changed default
that was not agreed, and to step 1 when it solves another problem than the story.

## Review

Ask in this order:

1. Does it serve a story, or is it a fix or a change that needs none?
2. Is it the smallest solution, and can nothing that exists do the same?
3. Do the rules of [message.md](message.md) hold?
4. Do the criteria of the story pass, and does the pull request name a test that fails without the
   change, or the manual check? Which line of the specification changed with the behaviour?
5. Is it free of errors?

If the answer to 1 is no, say why and stop. Otherwise answer all and list everything that must be
fixed. The comment says what the change gives the streamer, whether it fits, and what is wrong;
how to write the code is up to the author.

## Marks

- **Broken**: agreed, but the code does not do it now.
- **Planned**: the maintainers want it, the code does not do it. Work starts after "agreed" in the
  issue. It is not a promise of a version.
- **No test**: the code does it, but nothing checks it.
- **Manual**: checked before a release by a row of the [checklist](../docs/release-checklist.md).
- **Open**: a question without an answer. Do not choose, ask in the issue. The same when the text is
  silent about what the streamer sees or hears, or when two lines disagree. In a fix, keep what the
  program does now and name the question in the pull request.
