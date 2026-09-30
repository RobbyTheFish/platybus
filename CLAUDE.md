@AGENTS.md

## Claude Code specifics

- Project skills live in `.claude/skills/`: `add-connector`, `add-cli-command`,
  `add-api-endpoint`, `add-dashboard-widget`, `dev-stack`, `write-adr`. Use them for those tasks.
- To see the app running, use the `dev-stack` skill (lite mode, no Docker needed).
- The user communicates in Russian; answer in Russian. Code, identifiers, commit
  messages, code comments and English docs stay in English. `docs/PLAN.md` is in Russian.
