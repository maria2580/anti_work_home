from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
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


def cmd_serve_dashboard(port: int) -> int:
    """Serve the Quota Timeline UI on http://127.0.0.1:<port>/ for viewing outside Antigravity."""
    import http.server

    import dashboard

    html_path = SERVER_DIR.parent / "ui" / "dist" / "quota.html"
    handlers = {
        "app_quota_dashboard": lambda a: dashboard.build_dashboard(
            hours=float(a.get("hours", 24)), refresh=bool(a.get("refresh", True))
        ),
        "app_dashboard_turns": lambda a: dashboard.session_turns(
            str(a.get("app", "")), str(a.get("cid", "")), a.get("start_ms"), a.get("end_ms")
        ),
        "app_export_dashboard": lambda a: _with_download(dashboard.export_zip(int(a["start_ms"]), int(a["end_ms"]))),
        "app_reveal_export": lambda a: dashboard.reveal_export(str(a.get("path", ""))),
    }

    def _with_download(res: dict[str, Any]) -> dict[str, Any]:
        if res.get("filename"):
            res["download_url"] = "/exports/" + urllib.parse.quote(res["filename"])
        return res

    static = {
        "/": ("quota.html", "text/html; charset=utf-8"),
        "/quota.html": ("quota.html", "text/html; charset=utf-8"),
        "/viewer.html": ("viewer.html", "text/html; charset=utf-8"),
    }

    class Handler(http.server.BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            route = urllib.parse.unquote(self.path.split("?")[0])
            if route in static:
                fname, ctype = static[route]
                path = html_path.parent / fname
                if not path.exists():
                    self._send(404, f"ui/dist/{fname} not built".encode(), "text/plain; charset=utf-8")
                    return
                self._send(200, path.read_bytes(), ctype)
            elif route.startswith("/exports/"):
                # only plain file names directly inside the export folder
                name = route[len("/exports/"):]
                path = dashboard.export_dir() / name
                if "/" in name or "\\" in name or not name.endswith((".zip", ".json")) or not path.is_file():
                    self._send(404, b"not found", "text/plain; charset=utf-8")
                    return
                ctype = "application/zip" if name.endswith(".zip") else "application/json; charset=utf-8"
                self._send(200, path.read_bytes(), ctype)
            else:
                self._send(404, b"not found", "text/plain; charset=utf-8")

        def do_POST(self) -> None:  # noqa: N802
            name = self.path.rsplit("/", 1)[-1]
            handler = handlers.get(name)
            if not self.path.startswith("/api/") or handler is None:
                self._send(404, b"{}", "application/json")
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                args = json.loads(self.rfile.read(length) or b"{}")
                data = handler(args)
                payload = {"structuredContent": data, "isError": bool(data.get("error"))}
            except Exception as exc:  # report to the page instead of dropping the connection
                payload = {"structuredContent": {"error": str(exc)}, "isError": True}
            self._send(200, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Quota Timeline: http://127.0.0.1:{port}/  (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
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
    parser.add_argument(
        "--export",
        nargs=2,
        metavar=("START", "END"),
        help="Export the Quota Timeline ZIP for a period, e.g. --export 2026-12-11T00:00 2026-12-11T23:59 (local time)",
    )
    parser.add_argument(
        "--serve-dashboard",
        nargs="?",
        type=int,
        const=8777,
        default=0,
        metavar="PORT",
        help="Serve the Quota Timeline UI on http://127.0.0.1:PORT/ (default 8777)",
    )

    args = parser.parse_args()
    if args.export:
        import dashboard
        from datetime import datetime

        def _ms(text: str) -> int:
            dt = datetime.fromisoformat(text)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=collector.KST)
            return int(dt.timestamp() * 1000)

        res = dashboard.export_zip(_ms(args.export[0]), _ms(args.export[1]))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 1 if res.get("error") else 0
    if args.serve_dashboard:
        return cmd_serve_dashboard(args.serve_dashboard)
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
