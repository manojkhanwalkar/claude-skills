# manoj-maintenance

Keeping the skills themselves consistent, cheap and well routed. Generated from [https://github.com/manojkhanwalkar/claude-skills](https://github.com/manojkhanwalkar/claude-skills) by `tools/skill_index.py build-plugin`; change the skills there, not here.

Skills: `token-efficiency-review`, `skill-routing-check`, `skills-review`.

Install it beside `manoj-core` (pull request review, CI and merge upkeep), from the marketplace that lists every category:

```bash
claude plugin marketplace add manojkhanwalkar/claude-skills
claude plugin install manoj-maintenance@manoj-claude-skills
```

Or in a session: `/plugin marketplace add manojkhanwalkar/claude-skills`, then `/plugin install manoj-maintenance@manoj-claude-skills`. Its skills are run as `/manoj-maintenance:<skill>`. Enable it per project with `enabledPlugins` in `.claude/settings.json` so each project lists only the skills it uses.
