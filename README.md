# manoj-security

Security, compliance, accessibility and crypto: audits, threat models, auth, post-quantum migration. Generated from [https://github.com/manojkhanwalkar/claude-skills](https://github.com/manojkhanwalkar/claude-skills) by `tools/skill_index.py build-plugin`; change the skills there, not here.

Skills: `owasp-top10`, `owasp-llm-top10`, `compliance-check`, `digital-regulation-check`, `ada-compatibility`, `secret-history-scan`, `threat-model`, `service-auth`, `crypto-review`, `logic-flaw-audit`.

Install it beside `manoj-core` (pull request review, CI and merge upkeep), from the marketplace that lists every category:

```bash
claude plugin marketplace add manojkhanwalkar/claude-skills
claude plugin install manoj-security@manoj-claude-skills
```

Or in a session: `/plugin marketplace add manojkhanwalkar/claude-skills`, then `/plugin install manoj-security@manoj-claude-skills`. Its skills are run as `/manoj-security:<skill>`. Enable it per project with `enabledPlugins` in `.claude/settings.json` so each project lists only the skills it uses.
