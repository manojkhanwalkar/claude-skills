# manoj-core

Pull request flow and upkeep: review, CI, conflicts, merge follow-up, tests, doc comments, deep review. Generated from [https://github.com/manojkhanwalkar/claude-skills](https://github.com/manojkhanwalkar/claude-skills) by `tools/skill_index.py build-plugin`; change the skills there, not here.

Skills: `pr-review`, `pr-walkthrough`, `fix-ci`, `resolve-conflicts`, `post-merge-sync`, `pr-triage`, `review-guidelines`, `test-gen`, `documenter`, `deep-review`, `project-status`, `repo-baseline`.

Install it from the marketplace that lists every category:

```bash
claude plugin marketplace add manojkhanwalkar/claude-skills
claude plugin install manoj-core@manoj-claude-skills
```

Or in a session: `/plugin marketplace add manojkhanwalkar/claude-skills`, then `/plugin install manoj-core@manoj-claude-skills`. Its skills are run as `/manoj-core:<skill>`. Enable it per project with `enabledPlugins` in `.claude/settings.json` so each project lists only the skills it uses.
