---
name: session-bridge
description: Browse local Claude Code and ChatGPT Codex sessions on this PC and continue any session in Antigravity with concise summary handoff. Also logs Antigravity quota (5-hour / weekly) in the background and archives Antigravity, Claude Code and Codex conversations hourly.
---

# AI Session Bridge

Use the `session-bridge` MCP tools to inspect local Claude Code (`~/.claude/projects/**/*.jsonl`) and Codex (`~/.codex/state_5.sqlite` + `~/.codex/thread_history_1.sqlite`) sessions without flooding the Antigravity chat window with every raw turn.

## MCP Tools

- `open_sessions(source="all", query="", workspace="", limit=200)` — Opens the interactive **AI Sessions** MCP App UI (available in the left sidebar `global` view and chat side pane `+` menu `aux_pane`) where the user can search, filter, read turn-by-turn `User`/`Assistant` message blocks, and hand off a session into Antigravity.
- `get_session_summary(source, session_id)` — Returns concise metadata and the latest `User`/`Assistant` exchange for a specific `"claude"` or `"codex"` session.
- `open_quota_dashboard(hours=24)` — Opens the **Quota Timeline** MCP App UI (sidebar `global` view and side pane `+` menu `aux_pane`). Top: per model group, 5-hour and weekly remaining quota, a red translucent band while each 5-hour timer runs (labelled with its start time), quota used per 10 minutes, and conversation volume. Click a band or drag to pick a period. Bottom: Antigravity conversations active in that period with the models/effort used (e.g. `Gemini 4 Hydrogen · Medium ×12`), User input and Agent output sizes in characters; click one to read the requests and responses of that period. Character counts show conversation size, not quota cost. Each session shows its desktop name.
  - **내보내기 (Export)**: pick a start and end date/time; the server writes `quota-export_<HOST>_<start>_<end>.zip` into the Downloads folder (`SESSION_BRIDGE_EXPORT_DIR` overrides) and the dialog offers to open that folder. The ZIP holds `Quota Timeline Viewer.html` (offline viewer, no backend) and a `<HOST>/export_<start>_<end>.json` folder with that period's quota samples, conversation activity, models and full request/response texts.
  - **Offline viewer**: unzip the exports of several desktops into one folder, open `Quota Timeline Viewer.html`, and choose that folder once (or drop folders/ZIPs onto the page; browsers do not let a local HTML list folders by itself). It shows the same UI with all desktops merged: conversation volume stacked per desktop in panel ③ and the desktop name next to each session.
  - `SESSION_BRIDGE_HOST_LABEL` sets a friendlier desktop name than the hostname (used for exports and quota log files).
- `quota_status()` — Current Antigravity quota per model group (5-hour and weekly remaining %, reset times), read from the local Antigravity language server; also records it in the quota log.
- `quota_report(hours=168)` — Analyzes the quota log (all PCs in the quota folder): current remaining quota and the estimated number **m** of full 5-hour windows that fit in the weekly limit.
- `collector_status()` — Last runs, errors and archive locations of the background collectors.
- `collect_now(task="all")` — Runs `quota`, `antigravity` (Antigravity conversations) or `external` (Claude Code/Codex) collection immediately.

## Background collection

While the MCP server runs (i.e. while Antigravity is open on this PC), a background thread:

| Task | Default interval | Output (under `~/.gemini/session-bridge-archive/`) |
|---|---|---|
| Quota sample | 10 min (written when changed, at least hourly) | `quota/quota_<HOST>.jsonl`, `quota/quota_<HOST>.csv` |
| Antigravity conversations | 60 min | `antigravity/<app>/raw/<id>.db` (verbatim SQLite snapshot), `antigravity/<app>/transcripts/<id>.jsonl` (User/Assistant turns with timestamps), `manifest.json` |
| Claude Code / Codex archive | 60 min | existing verbatim archive (`claude/`, `codex/`, `manifest.json`) |

Nothing is ever deleted. If a live conversation shrinks or is rewritten (rewind), the previous snapshot/transcript is moved to a `history/` folder first. Conversations deleted in Antigravity stay archived with `live_status: live_missing`. Idle conversation databases are read with SQLite `immutable=1`, so no `-wal`/`-shm` files are created in Antigravity's own folder. Logs: `logs/collector.log`.

Several MCP processes or PCs never collide: tasks are coordinated with lock files and per-task state, and each PC writes its own quota file.

### Environment variables (set in `mcp_config.json` → `env`)

- `SESSION_BRIDGE_QUOTA_DIR` — quota log folder. Point every PC at the same synced folder (e.g. Google Drive) so `quota_report` merges all PCs into one timeline.
- `SESSION_BRIDGE_QUOTA_INTERVAL_SEC` (600), `SESSION_BRIDGE_QUOTA_HEARTBEAT_SEC` (3600), `SESSION_BRIDGE_COLLECT_INTERVAL_SEC` (3600)
- `SESSION_BRIDGE_BACKGROUND=0` — disable background collection on this PC.
- `SESSION_BRIDGE_ARCHIVE_DIR` — archive root (default `~/.gemini/session-bridge-archive`).
- `SESSION_BRIDGE_ANTIGRAVITY_DIRS` — Antigravity app-data folders to collect (default: every `~/.gemini/*` folder with `conversation_summaries.db`).

## CLI Helper (`server/sync_cli.py`)

For terminal-driven listing or importing via `ConversationService`:

```powershell
python "${PLUGIN_ROOT}/server/sync_cli.py" --list --limit 20
python "${PLUGIN_ROOT}/server/sync_cli.py" --import claude:<session_id> --mode summary
python "${PLUGIN_ROOT}/server/sync_cli.py" --import codex:<session_id> --mode summary
python "${PLUGIN_ROOT}/server/sync_cli.py" --quota
python "${PLUGIN_ROOT}/server/sync_cli.py" --quota-report --hours 168
python "${PLUGIN_ROOT}/server/sync_cli.py" --collect            # all tasks now
python "${PLUGIN_ROOT}/server/sync_cli.py" --collector-status
python "${PLUGIN_ROOT}/server/sync_cli.py" --serve-dashboard 8777   # Quota Timeline in a normal browser: http://127.0.0.1:8777/
```

The UI bundles (`ui/dist/app.html`, `ui/dist/quota.html`) are committed; rebuild after editing `ui/*.ts` with `npm ci && npm run build` in `ui/` (or `sync-plugin.ps1 -BuildUi`).
