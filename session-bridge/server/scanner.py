from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import archive

KST = timezone(timedelta(hours=9))

_SYSTEM_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL | re.IGNORECASE)
_LOCAL_CMD_BOILERPLATE_RE = re.compile(
    r"^\s*(?:<local-command-caveat>.*?</local-command-caveat>|<local-command-stdout>.*?</local-command-stdout>)\s*$",
    re.DOTALL | re.IGNORECASE,
)

# In-memory cache for parsed Claude session metadata keyed by filepath -> (mtime_ns, size, meta_dict)
_CLAUDE_META_CACHE: dict[str, tuple[int, int, dict[str, Any] | None]] = {}
# In-memory cache for parsed Codex rollout summary keyed by filepath -> (mtime_ns, size, (turn_count, last_preview, last_ts))
_CODEX_ROLLOUT_CACHE: dict[str, tuple[int, int, tuple[int, str, str]]] = {}

_CODEX_SYSTEM_USER_PREFIXES = (
    "<environment_context>",
    "# AGENTS.md",
    "<permissions instructions>",
    "<collaboration_mode>",
    "<turn_aborted>",
)


def _home_dir() -> Path:
    return Path(os.path.expanduser("~"))


def _strip_win_extended_prefix(path_str: str | None) -> str:
    if not path_str:
        return ""
    s = str(path_str).strip()
    if s.startswith("\\\\?\\UNC\\"):
        return "\\\\" + s[8:]
    if s.startswith("\\\\?\\"):
        return s[4:]
    return s


def _epoch_to_iso(val: int | float | None, is_ms: bool = False) -> str:
    if val is None:
        return ""
    try:
        sec = float(val) / 1000.0 if is_ms else float(val)
        if sec <= 0:
            return ""
        dt = datetime.fromtimestamp(sec, tz=KST)
        return dt.isoformat(timespec="seconds")
    except Exception:
        return ""


def _normalize_iso(ts: str | None) -> str:
    if not ts:
        return ""
    s = str(ts).strip()
    if not s:
        return ""
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        else:
            dt = dt.astimezone(KST)
        return dt.isoformat(timespec="seconds")
    except Exception:
        return str(ts).strip()


def _truncate_title(text: str, max_len: int = 80) -> str:
    if not text:
        return ""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    first = lines[0] if lines else text.strip()
    first = re.sub(r"\s+", " ", first).strip()
    if len(first) <= max_len:
        return first
    return first[: max_len - 1].rstrip() + "…"


def _clean_codex_prompt_title(raw: str | None) -> str:
    if not raw:
        return ""
    s = str(raw).strip()
    marker = "## My request:"
    if marker in s:
        after = s.split(marker, 1)[1].strip()
        if after:
            return _truncate_title(after, 80)
    # Strip "# Files mentioned by the user:" preamble if present
    if s.startswith("# Files mentioned by the user:"):
        lines = [ln.strip() for ln in s.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        if lines:
            return _truncate_title(lines[-1], 80)
    return _truncate_title(s, 80)


def _extract_claude_user_text(content: Any) -> str:
    if isinstance(content, str):
        text = _SYSTEM_REMINDER_RE.sub("", content).strip()
        if not text or _LOCAL_CMD_BOILERPLATE_RE.match(text):
            return ""
        return text
    if isinstance(content, list):
        parts: list[str] = []
        has_image = False
        for item in content:
            if not isinstance(item, dict):
                continue
            itype = item.get("type")
            if itype == "text":
                t = _SYSTEM_REMINDER_RE.sub("", str(item.get("text") or "")).strip()
                if t and not _LOCAL_CMD_BOILERPLATE_RE.match(t):
                    parts.append(t)
            elif itype == "image":
                has_image = True
        joined = "\n\n".join(parts).strip()
        if not joined and has_image:
            return "[image]"
        return joined
    return ""


def _extract_claude_assistant_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text":
                t = str(item.get("text") or "").strip()
                if t:
                    parts.append(t)
        return "\n\n".join(parts).strip()
    return ""


def _parse_claude_file(path: Path, include_messages: bool = False) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    session_id = path.stem
    workspace = ""
    custom_title = ""
    ai_title = ""
    created_at = ""
    updated_at = ""
    first_user_text = ""
    last_preview = ""
    turn_count = 0
    messages: list[dict[str, Any]] = []

    try:
        with path.open("r", encoding="utf-8", errors="replace") as fp:
            for line in fp:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue

                if not isinstance(obj, dict):
                    continue

                if not workspace and obj.get("cwd"):
                    workspace = _strip_win_extended_prefix(str(obj["cwd"]))

                if obj.get("sessionId") and session_id == path.stem:
                    session_id = str(obj["sessionId"])

                rec_type = obj.get("type")
                if rec_type == "custom-title" and obj.get("customTitle"):
                    custom_title = str(obj["customTitle"]).strip()
                    continue
                if rec_type == "ai-title" and obj.get("aiTitle"):
                    ai_title = str(obj["aiTitle"]).strip()
                    continue

                if rec_type not in ("user", "assistant"):
                    continue
                if obj.get("isSidechain") or obj.get("isMeta"):
                    continue

                msg_obj = obj.get("message")
                if not isinstance(msg_obj, dict):
                    continue

                if rec_type == "user":
                    text = _extract_claude_user_text(msg_obj.get("content"))
                else:
                    text = _extract_claude_assistant_text(msg_obj.get("content"))

                if not text:
                    continue

                ts = _normalize_iso(obj.get("timestamp"))
                if ts:
                    if not created_at:
                        created_at = ts
                    updated_at = ts

                turn_count += 1
                if rec_type == "user" and not first_user_text:
                    first_user_text = text
                last_preview = text

                if include_messages:
                    messages.append(
                        {
                            "role": rec_type,
                            "timestamp": ts,
                            "content": text,
                        }
                    )
    except OSError:
        return None, []

    if turn_count == 0:
        return None, []

    if not workspace:
        workspace = path.parent.name

    try:
        stat = path.stat()
        mtime_iso = _epoch_to_iso(stat.st_mtime, is_ms=False)
        if not updated_at:
            updated_at = mtime_iso
        if not created_at:
            created_at = mtime_iso
    except OSError:
        pass

    title = custom_title or ai_title or _truncate_title(first_user_text, 80) or session_id
    preview = _truncate_title(last_preview, 140)

    meta = {
        "session_id": session_id,
        "source": "claude",
        "source_label": "Claude Code",
        "title": title,
        "workspace": workspace,
        "created_at": created_at,
        "updated_at": updated_at,
        "turn_count": turn_count,
        "preview": preview,
        "source_file": str(path),
    }
    return meta, messages


def _scan_claude_sessions(manifest: dict[str, Any] | None = None, archive_root: Path | None = None) -> list[dict[str, Any]]:
    root = archive_root or archive.get_archive_dir()
    m = manifest if manifest is not None else archive.sync_archive(root)
    sessions_map = m.get("sessions", {})

    sessions: list[dict[str, Any]] = []
    seen_paths: set[str] = set()

    for entry in sessions_map.values():
        if entry.get("source") != "claude":
            continue
        rel_arch = entry.get("archive_file")
        if not rel_arch:
            continue
        path = root / rel_arch
        if not path.exists():
            continue

        key = str(path)
        seen_paths.add(key)
        try:
            st = path.stat()
        except OSError:
            continue

        cached = _CLAUDE_META_CACHE.get(key)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            meta = cached[2]
        else:
            meta, _ = _parse_claude_file(path, include_messages=False)
            _CLAUDE_META_CACHE[key] = (st.st_mtime_ns, st.st_size, meta)

        if meta:
            enriched = dict(meta)
            enriched["archive_status"] = entry.get("status", "synced")
            enriched["original_file"] = entry.get("original_file", "")
            sessions.append(enriched)

    # Prune deleted files from cache
    stale = [k for k in _CLAUDE_META_CACHE if k not in seen_paths]
    for k in stale:
        del _CLAUDE_META_CACHE[k]

    return sessions


def _find_claude_entry(session_id: str, manifest: dict[str, Any], archive_root: Path) -> tuple[Path, dict[str, Any]] | None:
    sessions_map = manifest.get("sessions", {})
    direct = sessions_map.get(f"claude:{session_id}")
    if direct and direct.get("archive_file"):
        p = archive_root / direct["archive_file"]
        if p.exists():
            return p, direct
    for entry in sessions_map.values():
        if entry.get("source") == "claude" and entry.get("session_id") == session_id and entry.get("archive_file"):
            p = archive_root / entry["archive_file"]
            if p.exists():
                return p, entry
    return None


def _load_codex_index_titles() -> dict[str, str]:
    idx_path = _home_dir() / ".codex" / "session_index.jsonl"
    titles: dict[str, str] = {}
    if not idx_path.exists():
        return titles
    try:
        with idx_path.open("r", encoding="utf-8", errors="replace") as fp:
            for line in fp:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                tid = obj.get("id")
                tname = obj.get("thread_name")
                if tid and tname:
                    titles[str(tid)] = str(tname).strip()
    except OSError:
        pass
    return titles


def _open_sqlite_ro(db_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)


def _parse_codex_rollout(path: Path, include_messages: bool = False) -> tuple[int, str, str, list[dict[str, Any]]]:
    turn_count = 0
    last_preview = ""
    last_ts = ""
    messages: list[dict[str, Any]] = []

    try:
        with path.open("r", encoding="utf-8", errors="replace") as fp:
            for line in fp:
                if '"response_item"' not in line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if not isinstance(obj, dict) or obj.get("type") != "response_item":
                    continue
                payload = obj.get("payload")
                if not isinstance(payload, dict) or payload.get("type") != "message":
                    continue
                role = payload.get("role")
                if role not in ("user", "assistant"):
                    continue

                content_items = payload.get("content")
                parts: list[str] = []
                attachments: list[str] = []
                if isinstance(content_items, list):
                    for c in content_items:
                        if not isinstance(c, dict):
                            continue
                        ctype = c.get("type")
                        if ctype in ("input_text", "output_text", "text"):
                            t = str(c.get("text") or "").strip()
                            if t:
                                parts.append(t)
                        elif ctype:
                            attachments.append(f"[{ctype}]")
                elif isinstance(content_items, str) and content_items.strip():
                    parts.append(content_items.strip())

                text = "\n\n".join(parts).strip()
                if not text and attachments:
                    text = " ".join(attachments)
                if not text:
                    continue

                if role == "user" and text.startswith(_CODEX_SYSTEM_USER_PREFIXES):
                    continue

                ts = _normalize_iso(obj.get("timestamp"))
                if ts:
                    last_ts = ts

                turn_count += 1
                last_preview = text

                if include_messages:
                    msg: dict[str, Any] = {
                        "role": role,
                        "timestamp": ts,
                        "content": text,
                    }
                    phase = payload.get("phase")
                    if role == "assistant" and phase:
                        msg["phase"] = str(phase)
                    messages.append(msg)
    except OSError:
        return 0, "", "", []

    return turn_count, _truncate_title(last_preview, 140), last_ts, messages


def _parse_codex_sqlite_archive(path: Path, include_messages: bool = False) -> tuple[int, str, str, list[dict[str, Any]]]:
    turn_count = 0
    last_preview = ""
    last_ts = ""
    messages: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fp:
            for line in fp:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                parsed = _extract_codex_item_message(
                    str(row.get("item_type", "")),
                    str(row.get("item_json", "")),
                    row.get("created_at_ms"),
                )
                if not parsed:
                    continue
                turn_count += 1
                last_preview = parsed["content"]
                if parsed.get("timestamp"):
                    last_ts = parsed["timestamp"]
                if include_messages:
                    messages.append(parsed)
    except OSError:
        return 0, "", "", []
    return turn_count, _truncate_title(last_preview, 140), last_ts, messages


def _get_codex_archive_summary(arch_path: Path, archive_format: str) -> tuple[int, str, str]:
    key = str(arch_path)
    try:
        st = arch_path.stat()
    except OSError:
        return 0, "", ""

    cached = _CODEX_ROLLOUT_CACHE.get(key)
    if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]

    if archive_format == "codex_sqlite_rows":
        cnt, prev, last_ts, _ = _parse_codex_sqlite_archive(arch_path, include_messages=False)
    else:
        cnt, prev, last_ts, _ = _parse_codex_rollout(arch_path, include_messages=False)
    summary = (cnt, prev, last_ts)
    _CODEX_ROLLOUT_CACHE[key] = (st.st_mtime_ns, st.st_size, summary)
    return summary


def _scan_codex_sessions(manifest: dict[str, Any] | None = None, archive_root: Path | None = None) -> list[dict[str, Any]]:
    root = archive_root or archive.get_archive_dir()
    m = manifest if manifest is not None else archive.sync_archive(root)
    sessions_map = m.get("sessions", {})

    sessions: list[dict[str, Any]] = []
    for entry in sessions_map.values():
        if entry.get("source") != "codex":
            continue
        rel_arch = entry.get("archive_file")
        if not rel_arch:
            continue
        arch_path = root / rel_arch
        if not arch_path.exists():
            continue

        arch_format = entry.get("archive_format", "jsonl")
        turn_count, r_preview, r_last_ts = _get_codex_archive_summary(arch_path, arch_format)
        if turn_count == 0:
            continue

        tid_str = str(entry.get("session_id") or "")
        clean_name = str(entry.get("codex_name") or "").strip()
        raw_title = entry.get("codex_raw_title") or ""
        first_msg = entry.get("codex_first_user_message") or ""
        fallback_title = _clean_codex_prompt_title(first_msg or raw_title)
        final_title = clean_name or fallback_title or tid_str
        if entry.get("codex_archived"):
            final_title = f"[Archived] {final_title}"

        preview = r_preview or _clean_codex_prompt_title(first_msg or raw_title) or final_title
        updated_iso = str(entry.get("updated_at") or "")
        if r_last_ts and r_last_ts > updated_iso:
            updated_iso = r_last_ts

        sessions.append(
            {
                "session_id": tid_str,
                "source": "codex",
                "source_label": "Codex",
                "title": final_title,
                "workspace": str(entry.get("workspace") or ""),
                "created_at": str(entry.get("created_at") or ""),
                "updated_at": updated_iso,
                "turn_count": turn_count,
                "preview": _truncate_title(preview, 140),
                "source_file": str(arch_path),
                "original_file": str(entry.get("original_file") or ""),
                "archive_status": entry.get("status", "synced"),
            }
        )

    return sessions


def _extract_codex_item_message(item_type: str, item_json_str: str, created_at_ms: int | None) -> dict[str, Any] | None:
    try:
        item = json.loads(item_json_str)
    except Exception:
        return None
    if not isinstance(item, dict):
        return None

    ts = _epoch_to_iso(created_at_ms, is_ms=True)

    if item_type == "userMessage":
        parts: list[str] = []
        attachments: list[str] = []
        content = item.get("content")
        if isinstance(content, list):
            for c in content:
                if not isinstance(c, dict):
                    continue
                ctype = c.get("type")
                if ctype == "text":
                    t = str(c.get("text") or "").strip()
                    if t:
                        parts.append(t)
                elif ctype:
                    attachments.append(f"[{ctype}]")
        elif isinstance(content, str) and content.strip():
            parts.append(content.strip())

        text = "\n\n".join(parts).strip()
        if not text and attachments:
            text = " ".join(attachments)
        if not text:
            return None
        return {
            "role": "user",
            "timestamp": ts,
            "content": text,
        }

    if item_type == "agentMessage":
        text = str(item.get("text") or "").strip()
        if not text:
            return None
        msg: dict[str, Any] = {
            "role": "assistant",
            "timestamp": ts,
            "content": text,
        }
        phase = item.get("phase")
        if phase:
            msg["phase"] = str(phase)
        return msg

    return None


def _get_codex_session_detail(
    thread_id: str,
    manifest: dict[str, Any] | None = None,
    archive_root: Path | None = None,
) -> dict[str, Any] | None:
    root = archive_root or archive.get_archive_dir()
    m = manifest if manifest is not None else archive.sync_archive(root)
    entry = m.get("sessions", {}).get(f"codex:{thread_id}")
    if not entry or not entry.get("archive_file"):
        return None

    arch_path = root / entry["archive_file"]
    if not arch_path.exists():
        return None

    arch_format = entry.get("archive_format", "jsonl")
    if arch_format == "codex_sqlite_rows":
        _, _, r_last_ts, messages = _parse_codex_sqlite_archive(arch_path, include_messages=True)
    else:
        _, _, r_last_ts, messages = _parse_codex_rollout(arch_path, include_messages=True)

    clean_name = str(entry.get("codex_name") or "").strip()
    raw_title = entry.get("codex_raw_title") or ""
    first_msg = entry.get("codex_first_user_message") or ""
    fallback_title = _clean_codex_prompt_title(first_msg or raw_title)
    final_title = clean_name or fallback_title or thread_id
    if entry.get("codex_archived"):
        final_title = f"[Archived] {final_title}"

    updated_iso = str(entry.get("updated_at") or "")
    if r_last_ts and r_last_ts > updated_iso:
        updated_iso = r_last_ts

    meta = {
        "session_id": thread_id,
        "source": "codex",
        "source_label": "Codex",
        "title": final_title,
        "workspace": str(entry.get("workspace") or ""),
        "created_at": str(entry.get("created_at") or ""),
        "updated_at": updated_iso,
        "turn_count": len(messages),
        "preview": _truncate_title(messages[-1]["content"], 140) if messages else "",
        "source_file": str(arch_path),
        "original_file": str(entry.get("original_file") or ""),
        "archive_status": entry.get("status", "synced"),
    }
    meta["messages"] = messages
    meta["summary_handoff_prompt"] = build_summary_handoff_prompt(meta, messages)
    return meta


def build_summary_handoff_prompt(meta: dict[str, Any], messages: list[dict[str, Any]]) -> str:
    last_user = None
    last_assistant = None
    for m in messages:
        if m.get("role") == "user":
            last_user = m
        elif m.get("role") == "assistant":
            # Prefer final_answer over commentary when available, otherwise latest assistant turn
            if last_assistant is None or m.get("phase") != "commentary" or last_assistant.get("phase") == "commentary":
                last_assistant = m

    def _clip(text: str, limit: int = 1800) -> str:
        if len(text) <= limit:
            return text
        return text[:limit].rstrip() + "\n...(truncated)"

    lines = [
        f"외부 AI 세션({meta.get('source_label')})의 요약 맥락이 연결되었습니다. 전체 턴별 대화 내역은 원본 세션 또는 AI Sessions 뷰어에서 확인할 수 있습니다.",
        "이 맥락을 기억해 두고, 이어서 대화를 계속할 준비가 되었다는 짧은 확인 답변(한국어 1~2줄)만 먼저 답해주세요.",
        "",
        f"- Title: {meta.get('title')}",
        f"- Session ID: {meta.get('session_id')}",
        f"- Source: {meta.get('source')}",
        f"- Workspace: {meta.get('workspace')}",
        f"- Source File: {meta.get('source_file')}",
        f"- Updated At: {meta.get('updated_at')}",
        f"- Total Turns: {len(messages)}",
    ]

    if last_user or last_assistant:
        lines.append("")
        lines.append("## Latest Context")
    if last_user:
        ts = f" ({last_user['timestamp']})" if last_user.get("timestamp") else ""
        lines.append(f"### Latest User{ts}")
        lines.append(_clip(str(last_user.get("content", ""))))
        lines.append("")
    if last_assistant:
        ts = f" ({last_assistant['timestamp']})" if last_assistant.get("timestamp") else ""
        lines.append(f"### Latest Assistant{ts}")
        lines.append(_clip(str(last_assistant.get("content", ""))))

    return "\n".join(lines).strip()


def build_full_handoff_prompt(meta: dict[str, Any], messages: list[dict[str, Any]]) -> str:
    lines = [
        f"다음은 외부 AI 세션({meta.get('source_label')})에서 가져온 전체 대화 내역입니다. 이 맥락을 기억해 두고, 이어서 대화를 계속할 준비가 되었다는 짧은 확인 답변(한국어 1~2줄)만 먼저 답해주세요.",
        "",
        f"- Title: {meta.get('title')}",
        f"- Session ID: {meta.get('session_id')}",
        f"- Source: {meta.get('source')}",
        f"- Workspace: {meta.get('workspace')}",
        f"- Source File: {meta.get('source_file')}",
        f"- Total Turns: {len(messages)}",
        "",
        "## Imported Transcript",
    ]
    for m in messages:
        role_label = "User" if m.get("role") == "user" else "Assistant"
        ts = f" ({m['timestamp']})" if m.get("timestamp") else ""
        lines.append(f"### {role_label}{ts}")
        lines.append(str(m.get("content", "")))
        lines.append("")
    return "\n".join(lines).strip()


def list_sessions(
    source: str = "all",
    query: str = "",
    workspace: str = "",
    limit: int = 200,
) -> dict[str, Any]:
    archive_root = archive.get_archive_dir()
    manifest = archive.sync_archive(archive_root)
    claude_sessions = _scan_claude_sessions(manifest=manifest, archive_root=archive_root)
    codex_sessions = _scan_codex_sessions(manifest=manifest, archive_root=archive_root)

    all_sessions = claude_sessions + codex_sessions
    all_sessions.sort(key=lambda s: s.get("updated_at") or "", reverse=True)

    counts = {
        "all": len(all_sessions),
        "claude": len(claude_sessions),
        "codex": len(codex_sessions),
    }

    workspaces = sorted({s["workspace"] for s in all_sessions if s.get("workspace")})

    filtered = all_sessions
    src = (source or "all").strip().lower()
    if src in ("claude", "codex"):
        filtered = [s for s in filtered if s["source"] == src]

    ws = (workspace or "").strip()
    if ws:
        ws_lower = ws.lower()
        filtered = [s for s in filtered if (s.get("workspace") or "").lower() == ws_lower]

    q = (query or "").strip().lower()
    if q:
        filtered = [
            s
            for s in filtered
            if q in (s.get("title") or "").lower()
            or q in (s.get("preview") or "").lower()
            or q in (s.get("workspace") or "").lower()
            or q in (s.get("session_id") or "").lower()
        ]

    safe_limit = max(1, min(int(limit or 200), 1000))
    return {
        "sessions": filtered[:safe_limit],
        "total_matched": len(filtered),
        "counts": counts,
        "workspaces": workspaces,
    }


def get_session(source: str, session_id: str) -> dict[str, Any] | None:
    src = (source or "").strip().lower()
    sid = (session_id or "").strip()
    if not sid:
        return None

    archive_root = archive.get_archive_dir()
    manifest = archive.sync_archive(archive_root)

    if src == "claude":
        found = _find_claude_entry(sid, manifest=manifest, archive_root=archive_root)
        if not found:
            return None
        path, entry = found
        meta, messages = _parse_claude_file(path, include_messages=True)
        if not meta:
            return None
        meta["archive_status"] = entry.get("status", "synced")
        meta["original_file"] = entry.get("original_file", "")
        meta["messages"] = messages
        meta["summary_handoff_prompt"] = build_summary_handoff_prompt(meta, messages)
        return meta

    if src == "codex":
        return _get_codex_session_detail(sid, manifest=manifest, archive_root=archive_root)

    return None
