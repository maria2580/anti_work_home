from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

SERVER_DIR = Path(__file__).resolve().parent
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import archive
import collector
import scanner

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def _call_conversation_service(method: str, payload: dict[str, Any]) -> dict[str, Any]:
    address = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not address or not csrf:
        raise RuntimeError(
            "ANTIGRAVITY_LS_ADDRESS and ANTIGRAVITY_CSRF_TOKEN environment variables are required."
        )

    url = f"http://{address}/product.v1.ConversationService/{method}"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"ConversationService/{method} HTTP {exc.code}: {err_body}") from exc


def cmd_list(source: str, query: str, workspace: str, limit: int) -> int:
    data = scanner.list_sessions(source=source, query=query, workspace=workspace, limit=limit)
    counts = data["counts"]
    print(f"Total: {counts['all']} (Claude Code: {counts['claude']}, Codex: {counts['codex']})")
    print("-" * 80)
    for s in data["sessions"]:
        status = s.get("archive_status", "synced")
        status_tag = f" [{status}]" if status != "synced" else ""
        print(
            f"[{s['source']}:{s['session_id']}] ({s['turn_count']} turns){status_tag} "
            f"{s['updated_at']} | {s['workspace']}"
        )
        print(f"  Title: {s['title']}")
    return 0


def cmd_archive_status() -> int:
    archive.sync_archive()
    stats = archive.get_archive_stats()
    counts = stats["counts"]
    mb = stats["total_bytes"] / (1024 * 1024)
    print(f"Archive Dir : {stats['archive_dir']}")
    print(f"Total Size  : {mb:.2f} MiB ({stats['total_bytes']:,} bytes)")
    print(
        f"Sessions    : {counts['total']} "
        f"(synced: {counts['synced']}, live_missing: {counts['live_missing']}, "
        f"live_truncated_preserved: {counts['live_truncated_preserved']})"
    )
    return 0


def cmd_import(target: str, mode: str, model: str) -> int:
    if ":" not in target:
        raise SystemExit("Expected --import <source>:<session_id> (e.g. claude:<uuid> or codex:<uuid>)")
    source, session_id = target.split(":", 1)
    source = source.strip().lower()
    session_id = session_id.strip()

    detail = scanner.get_session(source=source, session_id=session_id)
    if not detail:
        raise SystemExit(f"Session not found: {source}:{session_id}")

    session_tag = f"session:{source}:{session_id}"
    existing_resp = _call_conversation_service(
        "ListConversations",
        {
            "pageSize": 20,
            "includeArchived": True,
            "tags": [session_tag],
        },
    )
    existing_list = existing_resp.get("conversations") or []
    if existing_list:
        existing = existing_list[0]
        print("Already Imported (Skipped duplicate):")
        print(f"  ID    : {existing.get('id')}")
        print(f"  Title : {(existing.get('annotations') or {}).get('title')}")
        print(f"  Tags  : {', '.join((existing.get('metadata') or {}).get('tags') or [])}")
        return 0

    if mode == "full":
        prompt_text = scanner.build_full_handoff_prompt(detail, detail["messages"])
    else:
        prompt_text = detail["summary_handoff_prompt"]

    prefix = "[Claude]" if source == "claude" else "[Codex]"
    title = f"{prefix} {detail['title']}"

    payload: dict[str, Any] = {
        "title": title,
        "tags": ["imported", source, session_tag],
        "model": model,
        "prompt": [{"text": prompt_text}],
    }
    project_id = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
    if project_id:
        payload["projectId"] = project_id

    res = _call_conversation_service("CreateConversation", payload)
    conv = res.get("conversation") or {}
    print("Created Conversation:")
    print(f"  ID       : {conv.get('id')}")
    print(f"  Title    : {(conv.get('annotations') or {}).get('title')}")
    print(f"  Tags     : {', '.join((conv.get('metadata') or {}).get('tags') or [])}")
    print(f"  Project  : {(conv.get('metadata') or {}).get('projectId')}")
    print(f"  RunState : {(conv.get('state') or {}).get('runState')}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="List or import local Claude Code / Codex sessions.")
    parser.add_argument("--list", action="store_true", help="List discovered sessions")
    parser.add_argument("--archive-status", action="store_true", help="Sync and print verbatim archive statistics")
    parser.add_argument("--source", default="all", choices=["all", "claude", "codex"])
    parser.add_argument("--query", default="")
    parser.add_argument("--workspace", default="")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--import", dest="import_target", default="", help="Import <source>:<session_id>")
    parser.add_argument("--mode", default="summary", choices=["summary", "full"])
    parser.add_argument("--model", default="flash_lite")
    parser.add_argument("--quota", action="store_true", help="Fetch and record the current Antigravity quota")
    parser.add_argument("--quota-report", action="store_true", help="Analyze the recorded quota log")
    parser.add_argument("--hours", type=float, default=168.0, help="Window for --quota-report (hours)")
    parser.add_argument(
        "--collect",
        nargs="?",
        const="all",
        default="",
        choices=["all", "quota", "antigravity", "external"],
        help="Run background collectors now",
    )
    parser.add_argument("--collector-status", action="store_true", help="Show background collector status")

    args = parser.parse_args()
    if args.quota:
        print(collector.format_quota_sample(collector.sample_quota(force_write=True)))
        return 0
    if args.quota_report:
        print(collector.format_quota_report(collector.quota_report(hours=args.hours)))
        return 0
    if args.collect:
        names = list(collector.TASKS) if args.collect == "all" else [args.collect]
        for name in names:
            result = collector.run_task(name, force=True)
            print(f"{name}: {json.dumps(result, ensure_ascii=False) if result is not None else 'skipped (busy)'}")
        return 0
    if args.collector_status:
        print(collector.format_collector_status(collector.collector_status()))
        return 0
    if args.archive_status:
        return cmd_archive_status()
    if args.import_target:
        return cmd_import(args.import_target, args.mode, args.model)
    return cmd_list(args.source, args.query, args.workspace, args.limit)


if __name__ == "__main__":
    raise SystemExit(main())
