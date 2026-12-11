from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from locks import FileLock

KST = timezone(timedelta(hours=9))
CHUNK_SIZE = 1024 * 1024  # 1 MiB streaming hash/copy chunks


def _home_dir() -> Path:
    return Path(os.path.expanduser("~"))


def get_archive_dir() -> Path:
    override = os.environ.get("SESSION_BRIDGE_ARCHIVE_DIR", "").strip()
    if override:
        return Path(override)
    return _home_dir() / ".gemini" / "session-bridge-archive"


def _now_iso() -> str:
    return datetime.now(tz=KST).isoformat(timespec="seconds")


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
        return datetime.fromtimestamp(sec, tz=KST).isoformat(timespec="seconds")
    except Exception:
        return ""


def _sha256_prefix(path: Path, n_bytes: int) -> str:
    h = hashlib.sha256()
    remaining = n_bytes
    with path.open("rb") as fp:
        while remaining > 0:
            chunk = fp.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                break
            h.update(chunk)
            remaining -= len(chunk)
    return h.hexdigest()


def _count_lines(path: Path) -> int:
    count = 0
    with path.open("rb") as fp:
        while True:
            chunk = fp.read(CHUNK_SIZE)
            if not chunk:
                break
            count += chunk.count(b"\n")
    return count


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_manifest(archive_dir: Path | None = None) -> dict[str, Any]:
    root = archive_dir or get_archive_dir()
    mpath = root / "manifest.json"
    if not mpath.exists():
        return {"version": 1, "sessions": {}}
    try:
        data = json.loads(mpath.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("sessions"), dict):
            return data
    except Exception:
        pass
    return {"version": 1, "sessions": {}}


def _safe_filename(session_id: str) -> str:
    return "".join(c if c.isalnum() or c in ("-", "_", ".") else "_" for c in session_id)


def _sync_verbatim_jsonl(
    live_path: Path,
    arch_path: Path,
    entry: dict[str, Any] | None,
) -> tuple[str, int, int, str, int, int]:
    """Sync a live JSONL file to arch_path using strict verbatim append-only rules.

    Returns:
        (status, archived_bytes, archived_lines, prefix_sha256, live_mtime_ns, live_size)
    """
    st = live_path.stat()
    live_mtime_ns = st.st_mtime_ns
    live_size = st.st_size

    arch_exists = arch_path.exists()
    if entry and arch_exists:
        arch_size = arch_path.stat().st_size
        recorded_bytes = int(entry.get("archived_bytes") or arch_size)
        recorded_sha = str(entry.get("prefix_sha256") or "")
        recorded_lines = int(entry.get("archived_lines") or 0)

        if not recorded_sha and arch_size > 0:
            recorded_sha = _sha256_prefix(arch_path, arch_size)
            recorded_bytes = arch_size

        # Fast path: live file stat unchanged since last verified sync
        if (
            entry.get("live_mtime_ns") == live_mtime_ns
            and entry.get("live_size") == live_size
            and arch_size == recorded_bytes
        ):
            return "synced", recorded_bytes, recorded_lines, recorded_sha, live_mtime_ns, live_size

        # Anti-deletion / anti-truncation guard: never shrink or overwrite altered prefix
        if live_size < recorded_bytes:
            return (
                "live_truncated_preserved",
                arch_size,
                recorded_lines or _count_lines(arch_path),
                recorded_sha,
                live_mtime_ns,
                live_size,
            )

        live_prefix_sha = _sha256_prefix(live_path, recorded_bytes)
        if live_prefix_sha != recorded_sha:
            return (
                "live_truncated_preserved",
                arch_size,
                recorded_lines or _count_lines(arch_path),
                recorded_sha,
                live_mtime_ns,
                live_size,
            )

        if live_size == recorded_bytes:
            return "synced", recorded_bytes, recorded_lines, recorded_sha, live_mtime_ns, live_size

        # Verified append-only growth: append only the new tail bytes verbatim
        with live_path.open("rb") as src, arch_path.open("ab") as dst:
            src.seek(recorded_bytes)
            while True:
                chunk = src.read(CHUNK_SIZE)
                if not chunk:
                    break
                dst.write(chunk)
            dst.flush()

        new_size = arch_path.stat().st_size
        new_sha = _sha256_prefix(arch_path, new_size)
        new_lines = _count_lines(arch_path)
        return "synced", new_size, new_lines, new_sha, live_mtime_ns, live_size

    # Initial verbatim copy via temp file
    arch_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = arch_path.with_suffix(arch_path.suffix + ".tmp")
    h = hashlib.sha256()
    line_count = 0
    total_bytes = 0
    with live_path.open("rb") as src, tmp_path.open("wb") as dst:
        while True:
            chunk = src.read(CHUNK_SIZE)
            if not chunk:
                break
            dst.write(chunk)
            h.update(chunk)
            line_count += chunk.count(b"\n")
            total_bytes += len(chunk)
        dst.flush()
    os.replace(tmp_path, arch_path)
    return "synced", total_bytes, line_count, h.hexdigest(), live_mtime_ns, live_size


def _sync_codex_sqlite_rows(
    arch_path: Path,
    rows: list[tuple[int, str, str, int | None]],
    entry: dict[str, Any] | None,
) -> tuple[str, int, int, str]:
    """Fallback verbatim archive for legacy Codex sessions that only exist in SQLite."""
    existing_lines: list[bytes] = []
    if arch_path.exists():
        existing_lines = arch_path.read_bytes().splitlines(keepends=True)

    new_lines = [
        (
            json.dumps(
                {
                    "rollout_ordinal": int(ordinal),
                    "item_type": str(item_type),
                    "item_json": str(item_json),
                    "created_at_ms": created_at_ms,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
            + "\n"
        ).encode("utf-8")
        for ordinal, item_type, item_json, created_at_ms in rows
    ]

    if existing_lines:
        if len(new_lines) < len(existing_lines):
            return (
                "live_truncated_preserved",
                arch_path.stat().st_size,
                len(existing_lines),
                _sha256_prefix(arch_path, arch_path.stat().st_size),
            )
        if new_lines[: len(existing_lines)] != existing_lines:
            return (
                "live_truncated_preserved",
                arch_path.stat().st_size,
                len(existing_lines),
                _sha256_prefix(arch_path, arch_path.stat().st_size),
            )
        if len(new_lines) == len(existing_lines):
            sz = arch_path.stat().st_size
            return "synced", sz, len(existing_lines), _sha256_prefix(arch_path, sz)
        with arch_path.open("ab") as fp:
            for ln in new_lines[len(existing_lines) :]:
                fp.write(ln)
            fp.flush()
        sz = arch_path.stat().st_size
        return "synced", sz, len(new_lines), _sha256_prefix(arch_path, sz)

    arch_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = arch_path.with_suffix(arch_path.suffix + ".tmp")
    payload = b"".join(new_lines)
    tmp.write_bytes(payload)
    os.replace(tmp, arch_path)
    return "synced", len(payload), len(new_lines), hashlib.sha256(payload).hexdigest()


def _extract_claude_session_id(path: Path) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fp:
            for _ in range(30):
                line = fp.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if isinstance(obj, dict) and obj.get("sessionId"):
                    return str(obj["sessionId"])
    except OSError:
        pass
    return path.stem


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


def sync_archive(archive_dir: Path | None = None) -> dict[str, Any]:
    """Synchronize live Claude Code and Codex sessions into the verbatim append-only archive.

    - Preserves original JSONL bytes verbatim without transformation.
    - Appends only new tail bytes when an already-archived session grows cleanly.
    - Never deletes or overwrites archived sessions if live files are deleted or truncated.

    Serialized across threads and processes: two concurrent tail-appends to the same
    archive file would duplicate bytes. If another writer holds the lock for too long,
    the current manifest is returned unchanged.
    """
    root = archive_dir or get_archive_dir()
    lock = FileLock(root / ".locks" / "external_sync.lock", stale_sec=600)
    if not lock.acquire(timeout=60):
        return load_manifest(root)
    try:
        return _sync_archive_unlocked(root)
    finally:
        lock.release()


def _sync_archive_unlocked(root: Path) -> dict[str, Any]:
    manifest = load_manifest(root)
    sessions_map: dict[str, dict[str, Any]] = manifest["sessions"]
    seen_live_keys: set[str] = set()
    dirty = False

    # 1. Sync live Claude Code sessions
    projects_dir = _home_dir() / ".claude" / "projects"
    if projects_dir.exists():
        for path in projects_dir.rglob("*.jsonl"):
            if "subagents" in path.parts:
                continue
            try:
                st = path.stat()
            except OSError:
                continue
            if st.st_size == 0:
                continue

            # Key each distinct Claude .jsonl file by stem (disambiguating worktree duplicates)
            live_str = str(path)
            stem = path.stem
            base_key = f"claude:{stem}"
            key = base_key
            existing = sessions_map.get(key)
            if existing and existing.get("original_file") != live_str:
                h6 = hashlib.sha256(live_str.encode("utf-8")).hexdigest()[:6]
                key = f"claude:{stem}__{h6}"
                existing = sessions_map.get(key)

            sid = (existing or {}).get("session_id") or _extract_claude_session_id(path)
            seen_live_keys.add(key)

            safe_name = _safe_filename(key.split(":", 1)[1])
            rel_arch = f"claude/{safe_name}.jsonl"
            arch_path = root / rel_arch

            if (
                existing
                and existing.get("live_mtime_ns") == st.st_mtime_ns
                and existing.get("live_size") == st.st_size
                and arch_path.exists()
            ):
                continue

            status, abytes, alines, sha, mtime_ns, lsize = _sync_verbatim_jsonl(path, arch_path, existing)
            now = _now_iso()
            sessions_map[key] = {
                **(existing or {}),
                "source": "claude",
                "session_id": sid,
                "original_file": live_str,
                "archive_file": rel_arch,
                "archive_format": "jsonl",
                "archived_bytes": abytes,
                "archived_lines": alines,
                "prefix_sha256": sha,
                "live_mtime_ns": mtime_ns,
                "live_size": lsize,
                "status": status,
                "last_synced_at": now,
            }
            dirty = True

    # 2. Sync live Codex sessions
    codex_dir = _home_dir() / ".codex"
    state_db = codex_dir / "state_5.sqlite"
    history_db = codex_dir / "thread_history_1.sqlite"
    if state_db.exists():
        index_titles = _load_codex_index_titles()
        con_state = sqlite3.connect(f"file:{state_db}?mode=ro", uri=True, timeout=5.0)
        con_hist = (
            sqlite3.connect(f"file:{history_db}?mode=ro", uri=True, timeout=5.0)
            if history_db.exists()
            else None
        )
        try:
            rows = con_state.cursor().execute(
                """
                SELECT id, name, title, first_user_message, cwd, created_at, updated_at, rollout_path, archived
                FROM threads
                WHERE id NOT IN (SELECT child_thread_id FROM thread_spawn_edges)
                  AND (source IS NULL OR source NOT LIKE '%subagent%')
                ORDER BY updated_at DESC
                """
            ).fetchall()

            for tid, name, raw_title, first_msg, cwd, created_at, updated_at, rollout_path, archived in rows:
                tid_str = str(tid)
                key = f"codex:{tid_str}"
                existing = sessions_map.get(key)
                clean_rollout = _strip_win_extended_prefix(rollout_path)
                rollout_file = Path(clean_rollout) if clean_rollout else None

                clean_name = str(name).strip() if name else ""
                idx_name = index_titles.get(tid_str, "")
                meta_update = {
                    "codex_name": clean_name or idx_name or (existing or {}).get("codex_name", ""),
                    "codex_raw_title": str(raw_title or "") or (existing or {}).get("codex_raw_title", ""),
                    "codex_first_user_message": str(first_msg or "") or (existing or {}).get("codex_first_user_message", ""),
                    "workspace": _strip_win_extended_prefix(cwd) or (existing or {}).get("workspace", ""),
                    "created_at": _epoch_to_iso(created_at, is_ms=False) or (existing or {}).get("created_at", ""),
                    "updated_at": _epoch_to_iso(updated_at, is_ms=False) or (existing or {}).get("updated_at", ""),
                    "codex_archived": bool(archived),
                }

                if rollout_file and rollout_file.exists():
                    seen_live_keys.add(key)
                    try:
                        st = rollout_file.stat()
                    except OSError:
                        continue
                    rel_arch = f"codex/{_safe_filename(tid_str)}.jsonl"
                    arch_path = root / rel_arch

                    if (
                        existing
                        and existing.get("live_mtime_ns") == st.st_mtime_ns
                        and existing.get("live_size") == st.st_size
                        and arch_path.exists()
                        and existing.get("codex_name") == meta_update["codex_name"]
                        and existing.get("updated_at") == meta_update["updated_at"]
                    ):
                        continue

                    status, abytes, alines, sha, mtime_ns, lsize = _sync_verbatim_jsonl(
                        rollout_file, arch_path, existing
                    )
                    sessions_map[key] = {
                        **(existing or {}),
                        **meta_update,
                        "source": "codex",
                        "session_id": tid_str,
                        "original_file": clean_rollout,
                        "archive_file": rel_arch,
                        "archive_format": "jsonl",
                        "archived_bytes": abytes,
                        "archived_lines": alines,
                        "prefix_sha256": sha,
                        "live_mtime_ns": mtime_ns,
                        "live_size": lsize,
                        "status": status,
                        "last_synced_at": _now_iso(),
                    }
                    dirty = True
                elif con_hist is not None:
                    hist_rows = con_hist.cursor().execute(
                        """
                        SELECT rollout_ordinal, item_type, item_json, created_at_ms
                        FROM thread_items
                        WHERE thread_id = ? AND item_type IN ('userMessage', 'agentMessage')
                        ORDER BY rollout_ordinal ASC
                        """,
                        (tid_str,),
                    ).fetchall()
                    if not hist_rows:
                        continue
                    seen_live_keys.add(key)
                    rel_arch = f"codex/{_safe_filename(tid_str)}.sqlite_rows.jsonl"
                    arch_path = root / rel_arch
                    status, abytes, alines, sha = _sync_codex_sqlite_rows(arch_path, hist_rows, existing)
                    if (
                        not existing
                        or existing.get("archived_bytes") != abytes
                        or existing.get("status") != status
                        or existing.get("codex_name") != meta_update["codex_name"]
                    ):
                        sessions_map[key] = {
                            **(existing or {}),
                            **meta_update,
                            "source": "codex",
                            "session_id": tid_str,
                            "original_file": clean_rollout or str(history_db),
                            "archive_file": rel_arch,
                            "archive_format": "codex_sqlite_rows",
                            "archived_bytes": abytes,
                            "archived_lines": alines,
                            "prefix_sha256": sha,
                            "status": status,
                            "last_synced_at": _now_iso(),
                        }
                        dirty = True
        finally:
            con_state.close()
            if con_hist is not None:
                con_hist.close()

    # 3. Mark any archived sessions whose live source disappeared as live_missing (never delete!)
    for key, entry in sessions_map.items():
        if key not in seen_live_keys and entry.get("status") != "live_missing":
            entry["status"] = "live_missing"
            dirty = True

    if dirty:
        _atomic_write_json(root / "manifest.json", manifest)

    return manifest


def get_archive_stats(archive_dir: Path | None = None) -> dict[str, Any]:
    root = archive_dir or get_archive_dir()
    manifest = load_manifest(root)
    sessions = manifest.get("sessions", {})
    counts = {"total": len(sessions), "synced": 0, "live_missing": 0, "live_truncated_preserved": 0}
    total_bytes = 0
    for entry in sessions.values():
        st = entry.get("status", "synced")
        if st in counts:
            counts[st] += 1
        total_bytes += int(entry.get("archived_bytes") or 0)
    return {
        "archive_dir": str(root),
        "total_bytes": total_bytes,
        "counts": counts,
    }
