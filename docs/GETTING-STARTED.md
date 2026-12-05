# Getting started

You've installed these skills and want to know where to begin. This page takes about ten minutes. The [guided tour](SKILLS-AND-RULES.md) goes deeper once you're comfortable.

## What a skill is

A skill is a written procedure that [Claude Code](https://claude.com/claude-code) follows: a checklist with judgment built in, such as "review this pull request properly" or "check this code for security problems". You don't run a program; you ask Claude, and it follows the skill's steps with the tools it already has (git, the GitHub CLI, your test commands).

There are two ways to start one:

- **Type it** as a slash command: `/manoj-skills:pr-review 12` (installed as the full plugin), `/manoj-core:pr-review 12` (installed as category plugins: the prefix is the plugin that holds the skill) or `/pr-review 12` (cloned into `~/.claude/skills`). The examples below use the full plugin's prefix.
- **Just ask.** "Review and merge PR 12" makes Claude pick `pr-review` on its own, because the request matches the skill's description.

A skill never approves anything for you. When a decision is yours (merging past an open problem, accepting a risk, changing what a spec says), it stops and asks.

## Before you start

You need three things, once:

1. **Claude Code**, installed and signed in.
2. **The GitHub CLI**, signed in: run `gh auth login` and follow the prompts. Most skills read and write pull requests through it.
3. **The skills:** `claude plugin marketplace add manojkhanwalkar/claude-skills`, then `claude plugin install manoj-skills@manoj-claude-skills`.

Then open Claude Code inside one of your own repositories (`cd my-project && claude`).

## Your first ten minutes

1. **Make a small change** on a new branch: fix a typo, add a test, anything real but small. Commit it, push it and open a pull request (`gh pr create`).
2. **Ask for a review:** `/manoj-skills:pr-review <the PR number>`.
3. **Watch what it does.** For a small PR it reviews the change itself, runs the security check, fixes what's really wrong (with a test for each fix), waits for your CI to go green, and merges. A PR of 250 or more changed lines gets a second, independent reviewer and a written walkthrough first.
4. **Read the comment it leaves on the PR.** It's a table, one row per finding:

   | Finding | Severity | Outcome |
   |---|---|---|
   | What's wrong, in one line | Critical, High, Medium or Low | **Fixed** (with the commit), **Open** (why, and what decision it needs), or **Not a bug** (why) |

   Below the table, one line each on the tests, coverage and security checks. Anything Critical, High or Medium that's still open blocks the merge, and it tells you what it needs from you.
5. **After the merge,** run `/manoj-skills:post-merge-sync <the PR number>`. It tidies up: the branch, the docs, and the counter that schedules a whole-codebase review after every ten merged PRs that change code.

That's the loop most work goes through: change, PR, `pr-review`, merge, `post-merge-sync`.

## The skills to learn first

| Skill | Use it when | What you get |
|---|---|---|
| `pr-review` | A pull request is ready | Review, fixes with tests, a findings table, a merge when it's green |
| `fix-ci` | Your PR's checks went red | The real cause found and fixed, without switching tests off |
| `test-gen` | Coverage is too low | Tests that check real behaviour, with proof they catch bugs |
| `post-merge-sync` | Right after a merge | Branches cleaned up, docs and counters updated |
| `security-review` | You want a quick security look at your changes | Security problems in your changes. It's built into Claude Code, so type `/security-review` (no `manoj-skills:` prefix) |
| `pr-triage` | You've lost track of open PRs | A ranked list of what needs attention across your repositories |
| `spec-author` | You're writing or checking a spec | Numbered, testable requirements, and the code checked against them |

Everything else (performance, concurrency, APIs, accessibility, compliance, agents) is listed in the [README](../README.md#skills-at-a-glance). Most of those run automatically inside `pr-review` when your change touches their area, so you rarely call them yourself at first.

## Words you'll see

| Term | Meaning |
|---|---|
| **PR** | A pull request: a proposed change on GitHub, reviewed before it joins the main branch |
| **CI** | Continuous integration: the automatic build and tests GitHub runs on every PR |
| **Squash-merge** | Joining a PR's commits into one commit on the main branch |
| **Severity** | How much a finding matters: Critical and High can cause real harm, Medium will bite later, Low is polish |
| **Coverage** | The share of your code that tests run; the default target is 95% |
| **Diff** | The lines a change adds or removes |
| **Self-review / independent review** | Small PRs are reviewed by the same Claude session; large ones by a separate agent that didn't write the code |
| **Walkthrough** | A comment summarising a large PR for reviewers: what changed, where, and how risky it is |
| **Review rules** | Decisions you've recorded (in `.claude/review-rules.md`) so reviews stop raising them again |
| **Spec, FR, NFR** | A specification; its functional requirements (what it does) and non-functional ones (how fast, how safe) |
| **OWASP** | A widely used list of the most common security risks in web apps and in AI apps |
| **WCAG, ADA** | The accessibility standard for user interfaces, and the US law that refers to it |
| **MCP, A2A** | Protocols for connecting AI models to tools (MCP) and AI agents to each other (A2A) |

## When something goes wrong

- **"Blocked by a permission prompt":** Claude needed to do something you haven't allowed. It says what and why; allow it or do that step yourself.
- **It stops and asks a question:** that's by design. The decision is yours.
- **A check fails that you can't fix:** run `/manoj-skills:fix-ci <PR number>`.
- **You want it to stop flagging something on purpose:** `/manoj-skills:review-guidelines add "<the rule>"`.
