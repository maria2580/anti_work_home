from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

SERVER_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = SERVER_DIR.parent
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import mcp.types as types
from mcp.server.fastmcp import FastMCP

import collector
import dashboard
import scanner

APP_URI = "ui://session-bridge/app.html"
QUOTA_APP_URI = "ui://session-bridge/quota.html"

mcp = FastMCP("session-bridge")


def _app_html_path() -> Path:
    override = os.environ.get("SESSION_BRIDGE_APP_HTML", "").strip()
    if override:
        return Path(override)
    return PLUGIN_ROOT / "ui" / "dist" / "app.html"


@mcp.resource(
    APP_URI,
    name="AI Sessions UI",
    description="Interactive browser for local Claude Code and Codex sessions.",
    mime_type="text/html;profile=mcp-app",
    meta={"ui": {"prefersBorder": False}},
)
def app_html() -> str:
    html_path = _app_html_path()
    if not html_path.exists():
        return (
            "<!DOCTYPE html><html><body style='font-family:system-ui;padding:16px'>"
            "<h3>AI Sessions UI bundle not built</h3>"
            f"<p>Missing file: {html_path}</p>"
            "</body></html>"
        )
    return html_path.read_text(encoding="utf-8")


@mcp.resource(
    QUOTA_APP_URI,
    name="Quota Timeline UI",
    description="Antigravity quota timeline (5-hour windows, 10-minute usage) with the conversations of each period.",
    mime_type="text/html;profile=mcp-app",
    meta={"ui": {"prefersBorder": False}},
)
def quota_app_html() -> str:
    html_path = PLUGIN_ROOT / "ui" / "dist" / "quota.html"
    if not html_path.exists():
        return (
            "<!DOCTYPE html><html><body style='font-family:system-ui;padding:16px'>"
            "<h3>Quota Timeline UI bundle not built</h3>"
            f"<p>Missing file: {html_path}</p>"
            "</body></html>"
        )
    return html_path.read_text(encoding="utf-8")


def _dashboard_result(hours: float, refresh: bool) -> types.CallToolResult:
    data = dashboard.build_dashboard(hours=hours, refresh=refresh)
    text = (
        f"Quota timeline: last {hours:g}h, {sum(len(g['samples']) for g in data['groups'])} quota samples, "
        f"{len(data['sessions'])} active conversations."
    )
    return types.CallToolResult(content=[types.TextContent(type="text", text=text)], structuredContent=data)


@mcp.tool(
    name="open_quota_dashboard",
    title="Quota Timeline",
    description=(
        "Open the Antigravity quota timeline: 5-hour windows and 10-minute quota usage per model group on top, "
        "and below it the conversations of the selected period with their models, effort and User/Agent sizes."
    ),
    meta={
        "ui": {"resourceUri": QUOTA_APP_URI},
        "com.google.antigravity/ui": {
            "entrypoints": [
                {"type": "aux_pane", "title": "Quota Timeline"},
                {"type": "global", "title": "Quota Timeline"},
            ]
        },
    },
)
def open_quota_dashboard(hours: float = 24.0) -> types.CallToolResult:
    return _dashboard_result(hours, refresh=True)


@mcp.tool(
    name="app_quota_dashboard",
    title="Quota timeline data (app)",
    description="App-only tool returning quota timeline and conversation activity for the last `hours` hours.",
    meta={"ui": {"visibility": ["app"]}},
)
def app_quota_dashboard(hours: float = 24.0, refresh: bool = True) -> types.CallToolResult:
    return _dashboard_result(hours, refresh=refresh)


@mcp.tool(
    name="app_dashboard_turns",
    title="Conversation turns in a period (app)",
    description="App-only tool returning the User/Assistant turns of one Antigravity conversation between start_ms and end_ms.",
    meta={"ui": {"visibility": ["app"]}},
)
def app_dashboard_turns(app: str, cid: str, start_ms: int | None = None, end_ms: int | None = None) -> types.CallToolResult:
    data = dashboard.session_turns(app, cid, start_ms, end_ms)
    if data.get("error"):
        return types.CallToolResult(content=[types.TextContent(type="text", text=data["error"])], isError=True)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=f"{len(data['turns'])} turns of {data['title'] or cid}")],
        structuredContent=data,
    )


@mcp.tool(
    name="app_export_dashboard",
    title="Export quota timeline (app)",
    description=(
        "App-only tool: write a ZIP with an offline viewer HTML and this desktop's quota/conversation data "
        "for [start_ms, end_ms] into the Downloads folder (SESSION_BRIDGE_EXPORT_DIR overrides)."
    ),
    meta={"ui": {"visibility": ["app"]}},
)
def app_export_dashboard(start_ms: int, end_ms: int) -> types.CallToolResult:
    data = dashboard.export_zip(start_ms, end_ms)
    if data.get("error"):
        return types.CallToolResult(content=[types.TextContent(type="text", text=data["error"])], structuredContent=data, isError=True)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=f"Exported {data['sessions']} conversations to {data['path']}")],
        structuredContent=data,
    )


@mcp.tool(
    name="app_reveal_export",
    title="Show export in file manager (app)",
    description="App-only tool: open the folder of an exported ZIP in the desktop file manager.",
    meta={"ui": {"visibility": ["app"]}},
)
def app_reveal_export(path: str) -> types.CallToolResult:
    data = dashboard.reveal_export(path)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=data.get("error") or f"Opened {data.get('path')}")],
        structuredContent=data,
        isError=bool(data.get("error")),
    )


@mcp.tool(
    name="open_sessions",
    title="AI Sessions",
    description=(
        "Open the interactive browser for local Claude Code and ChatGPT Codex sessions "
        "on this PC, showing turn-by-turn message blocks and summary handoff into Antigravity."
    ),
    meta={
        "ui": {"resourceUri": APP_URI},
        "com.google.antigravity/ui": {
            "entrypoints": [
                {"type": "aux_pane", "title": "AI Sessions"},
                {"type": "global", "title": "AI Sessions"},
            ]
        },
    },
)
def open_sessions(
    source: str = "all",
    query: str = "",
    workspace: str = "",
    limit: int = 200,
) -> types.CallToolResult:
    data = scanner.list_sessions(
        source=source,
        query=query,
        workspace=workspace,
        limit=limit,
    )
    counts = data["counts"]
    summary_text = (
        f"Loaded {len(data['sessions'])} sessions "
        f"(total: {counts['all']} — Claude Code: {counts['claude']}, Codex: {counts['codex']})."
    )
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=summary_text)],
        structuredContent=data,
    )


@mcp.tool(
    name="app_list_sessions",
    title="List local AI sessions (app)",
    description="App-only tool to refresh and filter Claude Code and Codex sessions.",
    meta={"ui": {"visibility": ["app"]}},
)
def app_list_sessions(
    source: str = "all",
    query: str = "",
    workspace: str = "",
    limit: int = 200,
) -> types.CallToolResult:
    data = scanner.list_sessions(
        source=source,
        query=query,
        workspace=workspace,
        limit=limit,
    )
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=f"Listed {len(data['sessions'])} sessions.")],
        structuredContent=data,
    )


MAX_APP_RESPONSE_BYTES = 900_000
DEFAULT_PAGE_TURNS = 250
MAX_SINGLE_MESSAGE_CHARS = 200_000


def _json_wire_bytes(obj: Any) -> int:
    # Measure worst-case ASCII-escaped JSON size so both UTF-8 and \uXXXX encoders
    # stay comfortably below Antigravity's 2 MiB (2,097,152 bytes) proxy limit.
    return len(json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("utf-8"))


def _clip_message_content(msg: dict[str, Any], max_chars: int = MAX_SINGLE_MESSAGE_CHARS) -> dict[str, Any]:
    content = str(msg.get("content", ""))
    if len(content) <= max_chars:
        return dict(msg)
    clipped = dict(msg)
    clipped["content"] = f"{content[:max_chars].rstrip()}\n\n...(생략: 원본 {len(content):,}자)"
    return clipped


def _paginate_session_detail(
    detail: dict[str, Any],
    before: int | None = None,
    limit: int | None = None,
    max_bytes: int = MAX_APP_RESPONSE_BYTES,
) -> dict[str, Any]:
    all_messages = list(detail.get("messages") or [])
    total_count = len(all_messages)

    end = total_count if before is None else max(0, min(int(before), total_count))
    turn_limit = DEFAULT_PAGE_TURNS if limit is None else max(1, min(int(limit), 1000))

    # Build shell metadata to compute exact remaining byte budget for message items.
    shell = dict(detail)
    if before is not None:
        # Older-chunk fetches don't need to re-send the handoff prompt.
        shell["summary_handoff_prompt"] = ""
    shell["messages"] = []
    shell["total_messages"] = total_count
    shell["loaded_start"] = end
    shell["loaded_end"] = end
    shell["has_older"] = end > 0
    shell["older_count"] = end

    base_bytes = _json_wire_bytes(shell)
    budget = max(50_000, max_bytes - base_bytes - 2_000)

    kept_rev: list[dict[str, Any]] = []
    used_bytes = 0
    start_idx = end

    for idx in range(end - 1, -1, -1):
        if len(kept_rev) >= turn_limit:
            break
        msg = _clip_message_content(all_messages[idx])
        msg["turn_index"] = idx + 1
        msg_bytes = _json_wire_bytes(msg) + 2
        if used_bytes + msg_bytes > budget:
            if not kept_rev:
                # Guarantee progress even if a single message is extraordinarily large.
                shrink_chars = max(2_000, budget // 8)
                tiny = _clip_message_content(all_messages[idx], max_chars=shrink_chars)
                tiny["turn_index"] = idx + 1
                kept_rev.append(tiny)
                start_idx = idx
            break
        kept_rev.append(msg)
        used_bytes += msg_bytes
        start_idx = idx

    kept = list(reversed(kept_rev))
    shell["messages"] = kept
    shell["loaded_start"] = start_idx
    shell["loaded_end"] = end
    shell["has_older"] = start_idx > 0
    shell["older_count"] = start_idx
    return shell


@mcp.tool(
    name="app_get_session",
    title="Get session turns (app)",
    description=(
        "App-only tool to load turn-by-turn User/Assistant message blocks for a session, "
        "supporting reverse pagination via 'before' (0-based exclusive index) and 'limit'."
    ),
    meta={"ui": {"visibility": ["app"]}},
)
def app_get_session(
    source: str,
    session_id: str,
    before: int | None = None,
    limit: int | None = None,
) -> types.CallToolResult:
    detail = scanner.get_session(source=source, session_id=session_id)
    if not detail:
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=f"Session not found: {source}:{session_id}")],
            isError=True,
        )
    page = _paginate_session_detail(detail, before=before, limit=limit)
    shown = len(page.get("messages") or [])
    return types.CallToolResult(
        content=[
            types.TextContent(
                type="text",
                text=(
                    f"Loaded {shown} turns "
                    f"(#{page['loaded_start'] + 1}~#{page['loaded_end']} / {page['total_messages']}) "
                    f"for {detail['title']}"
                ),
            )
        ],
        structuredContent=page,
    )


@mcp.tool(
    name="get_session_summary",
    title="Get external AI session summary",
    description="Return concise metadata and the latest User/Assistant exchange for a local Claude or Codex session.",
)
def get_session_summary(source: str, session_id: str) -> str:
    detail = scanner.get_session(source=source, session_id=session_id)
    if not detail:
        return f"Session not found: {source}:{session_id}"
    return detail["summary_handoff_prompt"]


@mcp.tool(
    name="quota_status",
    title="Antigravity quota status",
    description=(
        "Read the current Antigravity quota (5-hour and weekly buckets per model group, with reset "
        "times) from the local Antigravity language server, record it in this PC's quota log, and return it."
    ),
)
def quota_status() -> str:
    return collector.format_quota_sample(collector.sample_quota(force_write=True))


@mcp.tool(
    name="quota_report",
    title="Antigravity quota usage report",
    description=(
        "Analyze the recorded quota log (all PCs whose logs are in the quota folder) for the last `hours` "
        "hours: current remaining 5-hour/weekly quota per model group and the estimated number m of full "
        "5-hour windows that fit in the weekly limit."
    ),
)
def quota_report(hours: float = 168.0) -> str:
    return collector.format_quota_report(collector.quota_report(hours=hours))


@mcp.tool(
    name="collector_status",
    title="Background collector status",
    description=(
        "Show the session-bridge background collectors on this PC: quota logging and hourly collection of "
        "Antigravity, Claude Code and Codex conversations (last runs, errors, archive locations)."
    ),
)
def collector_status() -> str:
    return collector.format_collector_status(collector.collector_status())


@mcp.tool(
    name="collect_now",
    title="Run collectors now",
    description=(
        "Run the background collectors immediately instead of waiting for their schedule. "
        "task: 'all', 'quota', 'antigravity' (Antigravity conversations) or 'external' (Claude Code/Codex)."
    ),
)
def collect_now(task: str = "all") -> str:
    names = list(collector.TASKS) if task.strip().lower() in ("", "all") else [task.strip().lower()]
    unknown = [n for n in names if n not in collector.TASKS]
    if unknown:
        return f"Unknown task: {', '.join(unknown)} (use all, quota, antigravity, external)"
    lines = []
    for name in names:
        result = collector.run_task(name, force=True)
        lines.append(f"- {name}: {json.dumps(result, ensure_ascii=False) if result is not None else '다른 프로세스가 실행 중이라 건너뜀'}")
    return "수집 실행 결과\n" + "\n".join(lines)


if __name__ == "__main__":
    collector.start_background()
    mcp.run(transport="stdio")
