---
name: session-bridge
description: Browse local Claude Code and ChatGPT Codex sessions on this PC and continue any session in Antigravity with concise summary handoff.
---

# AI Session Bridge

Use the `session-bridge` MCP tools to inspect local Claude Code (`~/.claude/projects/**/*.jsonl`) and Codex (`~/.codex/state_5.sqlite` + `~/.codex/thread_history_1.sqlite`) sessions without flooding the Antigravity chat window with every raw turn.

## MCP Tools

- `open_sessions(source="all", query="", workspace="", limit=200)` — Opens the interactive **AI Sessions** MCP App UI (available in the left sidebar `global` view and chat side pane `+` menu `aux_pane`) where the user can search, filter, read turn-by-turn `User`/`Assistant` message blocks, and hand off a session into Antigravity.
- `get_session_summary(source, session_id)` — Returns concise metadata and the latest `User`/`Assistant` exchange for a specific `"claude"` or `"codex"` session.

## CLI Helper (`server/sync_cli.py`)

For terminal-driven listing or importing via `ConversationService`:

```powershell
python "${PLUGIN_ROOT}/server/sync_cli.py" --list --limit 20
python "${PLUGIN_ROOT}/server/sync_cli.py" --import claude:<session_id> --mode summary
python "${PLUGIN_ROOT}/server/sync_cli.py" --import codex:<session_id> --mode summary
```
