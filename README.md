# manoj-build

Specs, ports and emulator fidelity. Generated from [https://github.com/manojkhanwalkar/claude-skills](https://github.com/manojkhanwalkar/claude-skills) by `tools/skill_index.py build-plugin`; change the skills there, not here.

Skills: `spec-author`, `javatopython-converter`, `port-parity`, `emulator-fidelity`.

Install it beside `manoj-core` (pull request review, CI and merge upkeep), from the marketplace that lists every category:

```bash
claude plugin marketplace add manojkhanwalkar/claude-skills
claude plugin install manoj-build@manoj-claude-skills
```

Or in a session: `/plugin marketplace add manojkhanwalkar/claude-skills`, then `/plugin install manoj-build@manoj-claude-skills`. Its skills are run as `/manoj-build:<skill>`. Enable it per project with `enabledPlugins` in `.claude/settings.json` so each project lists only the skills it uses.
