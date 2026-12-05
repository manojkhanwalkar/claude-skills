# manoj-agents

LLM agents and MCP: build, evaluate, cost, MCP servers and UIs, paper prototypes. Generated from [https://github.com/manojkhanwalkar/claude-skills](https://github.com/manojkhanwalkar/claude-skills) by `tools/skill_index.py build-plugin`; change the skills there, not here.

Skills: `agent-builder`, `agent-evals`, `mcp-builder`, `mcp-apps-ui`, `llm-cost-optimizer`, `paper-to-prototype`.

Install it beside `manoj-core` (pull request review, CI and merge upkeep), from the marketplace that lists every category:

```bash
claude plugin marketplace add manojkhanwalkar/claude-skills
claude plugin install manoj-agents@manoj-claude-skills
```

Or in a session: `/plugin marketplace add manojkhanwalkar/claude-skills`, then `/plugin install manoj-agents@manoj-claude-skills`. Its skills are run as `/manoj-agents:<skill>`. Enable it per project with `enabledPlugins` in `.claude/settings.json` so each project lists only the skills it uses.
