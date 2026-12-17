---
name: github-pull-requests
description: Use whenever the user asks to change, fix, build, update or review code in one of their GitHub repos. Work in a local copy, test, push to an odysseus/ branch, open a pull request, and watch its checks until they pass.
---

## When to Use

The user asks to change, fix, build, update or review code in one of their
GitHub repos, or to look into a failing build. You have the `github_*` tools from the GitHub connector. You can never merge
and never push to a main branch: you propose changes as pull requests, and the
user merges them. Don't ask for tokens or passwords; the connector holds them.

## Procedure

1. **Say what you're about to do** in one sentence, then start. Ask first only
   if the request is ambiguous *and* the work would be expensive to redo.
2. **Make a task list** with `todowrite` when the work has more than a couple
   of steps. Mark each item done as you finish it. The last item is always
   "check the work".
3. **Get a local copy** with `github_clone(repo)`. Work only inside the folder it
   returns. If it reports uncommitted changes, ask before discarding them.
4. **Understand before editing.** Read the README and the files involved
   (`read_file`, `grep`, `glob`). Look at how the project builds and tests:
   `.github/workflows/*.yml`, `package.json`, `pyproject.toml`, `pubspec.yaml`.
5. **Make the change** with `edit_file` / `apply_patch`. Keep it focused on what
   was asked; don't reformat unrelated code.
6. **Test locally** with `bash` using the project's own test commands. If tests
   can't run locally, say why and rely on the GitHub checks.
7. **Push** with `github_push_branch(path, branch, message)`. Use a short branch
   name that says what changed (`fix-scanner-crash`) and a commit message in
   the imperative ("Fix scanner crash on Android release builds").
8. **Open a pull request** with `github_open_pull_request`. In the description:
   what changed, why, how you tested it, and anything the user should check.
9. **Watch the checks.** Call `github_pr_status` until the summary is no longer
   "checks still running" (wait between calls, for example by checking other
   work, rather than calling it in a tight loop).
10. **If checks fail**, read `github_failed_logs`, find the real cause, fix it in
    the same copy, run `github_push_branch` again with the *same* branch name,
    and watch again. A failure caused by an outside service (rate limit,
    download error) is not a code problem: say so and re-run by pushing an
    empty commit only if the user wants.
11. **Finish briefly**: the pull request link, one line on what changed, the
    check result, and anything left for the user (for example "merge when
    ready"). Don't repeat every step you took.

## Pitfalls

- Never paste tokens, keys or `.env` contents into code, commits, comments or chat.
- Don't "fix" a test by deleting or weakening it unless the user agrees.
- If the user edits the repo on GitHub while you work, `github_clone` again
  before pushing so you don't undo their change.
- If a repo isn't on the connector's allow list, tell the user which setting
  to change instead of looking for a way around it.

## Verification

- `github_pr_status` says "all checks passed", or you have explained exactly
  which check fails and why.
- The pull request description matches what the diff actually does.
