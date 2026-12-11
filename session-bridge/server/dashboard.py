"""Data for the Quota Timeline dashboard (ui/quota.ts).

Top chart: per model group, the 5-hour and weekly remaining quota from the quota log, the
5-hour windows (red band from window start = resetTime - 5h until resetTime) and the quota
used in each 10-minute bin.
Bottom: Antigravity conversations active in a chosen time range, with User/Agent character
counts and the models (with effort) the agent used, built from the collector archive.

Everything is returned in one payload (epoch milliseconds, 10-minute bins) so the UI can
re-aggregate any selected range without another round trip; only the turn texts of one
session are fetched on demand (session_turns).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

import archive
import collector

BIN_MS = 10 * 60 * 1000
FIVE_HOURS_MS = 5 * 3600 * 1000
WINDOW_TOLERANCE_MS = 2 * 60 * 1000
MAX_GAP_MS = 90 * 60 * 1000
MAX_TURN_CHARS = 20_000
MAX_TURNS_BYTES = 850_000

_GEN_CACHE: dict[str, tuple[int, int, list[dict[str, Any]]]] = {}
_TRANSCRIPT_CACHE: dict[str, tuple[int, int, list[dict[str, Any]]]] = {}


def _ms(iso: str) -> int | None:
    dt = collector._parse_iso(iso) if iso else None
    return int(dt.timestamp() * 1000) if dt else None


def _bin(ms: int) -> int:
    return ms - (ms % BIN_MS)


# ---------------------------------------------------------------------------
# Quota series
# ---------------------------------------------------------------------------


def _quota_groups(start_ms: int, end_ms: int) -> tuple[list[dict[str, Any]], list[str]]:
    hours = max(1.0, (time.time() * 1000 - start_ms) / 3_600_000 + 6)  # extra 6h: windows started earlier
    records = collector.load_quota_records(hours)
    groups: dict[str, dict[str, Any]] = {}
    hosts: set[str] = set()
    for rec in records:
        t = int(rec["_dt"].timestamp() * 1000)
        hosts.add(str(rec.get("host") or ""))
        by_group: dict[str, dict[str, Any]] = {}
        for b in rec.get("buckets") or []:
            if b.get("kind") in ("5h", "weekly"):
                by_group.setdefault(b.get("group") or "", {})[b["kind"]] = b
        for gname, kinds in by_group.items():
            g = groups.setdefault(gname, {"name": gname, "samples": [], "windows": [], "drops": {}})
            h5 = kinds.get("5h") or {}
            wk = kinds.get("weekly") or {}
            h5_disabled = bool(h5.get("disabled"))
            g["samples"].append(
                [
                    t,
                    None if h5.get("remaining_fraction") is None or h5_disabled else round(float(h5["remaining_fraction"]), 5),
                    None if wk.get("remaining_fraction") is None else round(float(wk["remaining_fraction"]), 5),
                    1 if h5_disabled else 0,
                    _ms(h5.get("reset_time") or "") if not h5_disabled else None,
                    _ms(wk.get("reset_time") or ""),
                ]
            )

    out = []
    for g in groups.values():
        samples = g["samples"]
        windows: list[list[int]] = []
        for s in samples:
            h5, reset = s[1], s[4]
            if h5 is None or reset is None or h5 >= 0.9999:
                continue
            if windows and abs(windows[-1][1] - reset) <= WINDOW_TOLERANCE_MS:
                continue
            windows.append([reset - FIVE_HOURS_MS, reset])
        drops: dict[int, list[float]] = {}
        prev = None
        for s in samples:
            if prev is not None and 0 < s[0] - prev[0] <= MAX_GAP_MS:
                d5 = 0.0
                if s[1] is not None and prev[1] is not None:
                    same_window = s[4] is not None and prev[4] is not None and abs(s[4] - prev[4]) <= WINDOW_TOLERANCE_MS
                    if same_window or s[4] is None or prev[4] is None:
                        d5 = max(0.0, prev[1] - s[1])
                    elif s[4] - FIVE_HOURS_MS > prev[0]:
                        d5 = max(0.0, 1.0 - s[1])  # a new 5h window started after the previous sample
                elif s[1] is not None and prev[1] is None and s[4] is not None and s[4] - FIVE_HOURS_MS > prev[0]:
                    d5 = max(0.0, 1.0 - s[1])
                dw = max(0.0, prev[2] - s[2]) if s[2] is not None and prev[2] is not None else 0.0
                if d5 > 0 or dw > 0:
                    acc = drops.setdefault(_bin(s[0]), [0.0, 0.0])
                    acc[0] += d5
                    acc[1] += dw
            prev = s
        out.append(
            {
                "name": g["name"],
                "samples": [s for s in samples if start_ms - FIVE_HOURS_MS <= s[0] <= end_ms + BIN_MS],
                "windows": [w for w in windows if w[1] >= start_ms and w[0] <= end_ms],
                "drops": [
                    [b, round(v[0], 5), round(v[1], 5)] for b, v in sorted(drops.items()) if start_ms - BIN_MS <= b <= end_ms
                ],
            }
        )
    out.sort(key=lambda g: (0 if "gemini" in g["name"].lower() else 1, g["name"]))
    return out, sorted(h for h in hosts if h)


# ---------------------------------------------------------------------------
# Conversations
# ---------------------------------------------------------------------------


def _s(vals: list[Any] | None) -> str:
    if not vals or not isinstance(vals[0], (bytes, bytearray)):
        return ""
    try:
        return bytes(vals[0]).decode("utf-8")
    except UnicodeDecodeError:
        return ""


_EFFORT_RE = re.compile(r"^(.*?)\s*\(([^()]*)\)\s*$")


def _split_model(model_id: str, display: str) -> tuple[str, str]:
    if display:
        m = _EFFORT_RE.match(display)
        if m:
            return m.group(1).strip(), m.group(2).strip()
        return display.strip(), ""
    return model_id, ""


def _generations(raw_db: Path) -> list[dict[str, Any]]:
    """Model calls of one conversation: [{t (ms), step, model, effort, model_id}]."""
    try:
        st = raw_db.stat()
    except OSError:
        return []
    key = str(raw_db)
    cached = _GEN_CACHE.get(key)
    if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    gens: list[dict[str, Any]] = []
    try:
        con = collector._open_ro(raw_db)
        try:
            step_ms: dict[int, int] = {}
            for idx, md in con.execute("SELECT idx, metadata FROM steps"):
                ms = _ms(collector._pb_timestamp(md))
                if ms:
                    step_ms[int(idx)] = ms
            known = sorted(step_ms)
            for (data,) in con.execute("SELECT data FROM gen_metadata ORDER BY idx"):
                top = collector._pb_fields(data or b"")
                inner = top.get(1)
                if not inner or not isinstance(inner[0], (bytes, bytearray)):
                    continue
                f = collector._pb_fields(bytes(inner[0]))
                kv: dict[str, str] = {}
                for item in f.get(20, []):
                    if isinstance(item, (bytes, bytearray)):
                        pair = collector._pb_fields(bytes(item))
                        k = _s(pair.get(1))
                        if k:
                            kv[k] = _s(pair.get(2))
                step_raw = kv.get("last_step_index", "")
                step = int(step_raw) if step_raw.isdigit() else None
                t = step_ms.get(step) if step is not None else None
                if t is None and step is not None and known:
                    earlier = [i for i in known if i <= step]
                    t = step_ms[earlier[-1]] if earlier else None
                if t is None:
                    continue
                model, effort = _split_model(_s(f.get(19)), _s(f.get(21)))
                gens.append({"t": t, "step": step, "model": model or "unknown", "effort": effort, "model_id": _s(f.get(19))})
        finally:
            con.close()
    except Exception as exc:  # unknown schema on another LS version -> no model info, not a failure
        collector.log(f"dashboard: generations unreadable for {raw_db.name}: {type(exc).__name__}: {exc}")
    _GEN_CACHE[key] = (st.st_mtime_ns, st.st_size, gens)
    return gens


def _transcript(path: Path) -> list[dict[str, Any]]:
    try:
        st = path.stat()
    except OSError:
        return []
    key = str(path)
    cached = _TRANSCRIPT_CACHE.get(key)
    if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2]
    turns: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8", errors="replace") as fp:
        for line in fp:
            try:
                t = json.loads(line)
            except Exception:
                continue
            t["_ms"] = _ms(str(t.get("timestamp") or ""))
            turns.append(t)
    _TRANSCRIPT_CACHE[key] = (st.st_mtime_ns, st.st_size, turns)
    return turns


def _conversations() -> list[dict[str, Any]]:
    root = archive.get_archive_dir() / "antigravity"
    out = []
    if not root.is_dir():
        return out
    for app_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        manifest = collector._load_json(app_dir / "manifest.json", {})
        for cid, entry in (manifest.get("conversations") or {}).items():
            out.append({"app": app_dir.name, "cid": cid, "entry": entry, "dir": app_dir})
    return out


def _model_key(g: dict[str, Any]) -> str:
    return f"{g['model']}|{g['effort']}"


def build_dashboard(hours: float = 24.0, refresh: bool = True) -> dict[str, Any]:
    if refresh:
        _refresh_sources()
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - int(max(1.0, float(hours)) * 3_600_000)
    data = build_range(start_ms, end_ms)
    data["hours"] = hours
    return data


def build_range(start_ms: int, end_ms: int) -> dict[str, Any]:
    """Dashboard payload for an explicit [start_ms, end_ms] period of this desktop."""
    host = collector.host_name()
    groups, hosts = _quota_groups(start_ms, end_ms)

    convs = _conversations()
    titles = {c["cid"]: (c["entry"].get("title") or "") for c in convs}
    model_index: dict[str, int] = {}
    models: list[str] = []
    sessions = []
    activity: dict[int, list[int]] = {}
    for c in convs:
        entry, app_dir = c["entry"], c["dir"]
        bins: dict[int, list[int]] = {}
        for t in _transcript(app_dir / (entry.get("transcript_file") or f"transcripts/{c['cid']}.jsonl")):
            ms = t.get("_ms")
            if not ms or ms < start_ms or ms > end_ms:
                continue
            n = len(str(t.get("content") or ""))
            b = bins.setdefault(_bin(ms), [0, 0, 0, 0])
            a = activity.setdefault(_bin(ms), [0, 0])
            if t.get("role") == "user":
                b[0] += n
                b[2] += 1
                a[0] += n
            else:
                b[1] += n
                b[3] += 1
                a[1] += n
        gens = []
        for g in _generations(app_dir / (entry.get("raw_file") or f"raw/{c['cid']}.db")):
            if start_ms <= g["t"] <= end_ms:
                k = _model_key(g)
                if k not in model_index:
                    model_index[k] = len(models)
                    models.append(k)
                gens.append([g["t"], model_index[k]])
        if not bins and not gens:
            continue
        parent = entry.get("parent_conversation_id") or ""
        workspaces = entry.get("workspaces") or []
        sessions.append(
            {
                "key": f"{host}/{c['app']}/{c['cid']}",
                "host": host,
                "app": c["app"],
                "cid": c["cid"],
                "title": entry.get("title") or "",
                "parent": parent,
                "parent_title": titles.get(parent, "") if parent else "",
                "workspace": workspaces[0] if workspaces else "",
                "live_status": entry.get("live_status", ""),
                "bins": [[b, *v] for b, v in sorted(bins.items())],
                "gens": gens,
            }
        )
    return {
        "generated_at": int(time.time() * 1000),
        "start": start_ms,
        "end": end_ms,
        "hours": round((end_ms - start_ms) / 3_600_000, 3),
        "host": host,
        "hosts": [host],
        "bin_ms": BIN_MS,
        "groups": groups,
        "quota_hosts": hosts,
        "models": models,
        "sessions": sessions,
        "activity": [[b, v[0], v[1]] for b, v in sorted(activity.items())],
        "quota_dir": str(collector.quota_dir()),
    }


def _refresh_sources() -> None:
    """Bring the archive up to date before drawing (cheap when nothing changed)."""
    try:
        last = collector._load_json(collector._state_dir() / "antigravity.json", {})
        if time.time() - float(last.get("last_run") or 0) > 120:
            collector.run_task("antigravity", force=True)
    except Exception as exc:
        collector.log(f"dashboard refresh (antigravity) failed: {exc}")
    try:
        last = collector._load_json(collector._state_dir() / "quota.json", {})
        if time.time() - float(last.get("last_run") or 0) > 60:
            collector.run_task("quota", force=True)
    except Exception as exc:
        collector.log(f"dashboard refresh (quota) failed: {exc}")


def session_turns(
    app: str,
    cid: str,
    start_ms: int | None = None,
    end_ms: int | None = None,
    max_chars: int = MAX_TURN_CHARS,
    max_bytes: int | None = MAX_TURNS_BYTES,
) -> dict[str, Any]:
    root = archive.get_archive_dir() / "antigravity" / collector._safe(app)
    manifest = collector._load_json(root / "manifest.json", {})
    entry = (manifest.get("conversations") or {}).get(cid)
    if not entry:
        return {"error": f"conversation not found: {app}/{cid}"}
    turns = _transcript(root / (entry.get("transcript_file") or f"transcripts/{cid}.jsonl"))
    gens = _generations(root / (entry.get("raw_file") or f"raw/{cid}.db"))
    # key=: several calls can share a step index, and dicts are not orderable
    gen_steps = sorted(((g["step"], g) for g in gens if g.get("step") is not None), key=lambda x: x[0])

    def model_for(step: int) -> str:
        best = None
        for s, g in gen_steps:
            if s < step:
                best = g
            else:
                break
        if not best:
            return ""
        return f"{best['model']} · {best['effort']}" if best["effort"] else best["model"]

    selected = []
    for t in turns:
        ms = t.get("_ms")
        if start_ms is not None and (ms is None or ms < start_ms):
            continue
        if end_ms is not None and (ms is None or ms > end_ms):
            continue
        selected.append(t)

    out_turns = []
    used = 0
    truncated = 0
    for t in selected:
        content = str(t.get("content") or "")
        full_len = len(content)
        if max_chars and full_len > max_chars:
            content = content[:max_chars].rstrip() + f"\n\n...(생략: 원본 {full_len:,}자)"
        item = {
            "step": t.get("step"),
            "role": t.get("role"),
            "ts": t.get("_ms"),
            "chars": full_len,
            "content": content,
            "model": model_for(int(t.get("step") or 0)) if t.get("role") == "assistant" else "",
        }
        if max_bytes is not None:
            size = len(json.dumps(item, ensure_ascii=True))
            if used + size > max_bytes:
                truncated = len(selected) - len(out_turns)
                break
            used += size
        out_turns.append(item)
    return {
        "app": app,
        "cid": cid,
        "host": collector.host_name(),
        "title": entry.get("title") or "",
        "workspace": (entry.get("workspaces") or [""])[0],
        "start": start_ms,
        "end": end_ms,
        "turns": out_turns,
        "omitted": truncated,
    }


# ---------------------------------------------------------------------------
# Export: a ZIP with an offline viewer and this desktop's data for a period
# ---------------------------------------------------------------------------

EXPORT_FORMAT = "session-bridge-quota-export"
EXPORT_VERSION = 1
EXPORT_MAX_TURN_CHARS = 200_000
VIEWER_NAME = "Quota Timeline Viewer.html"
PLUGIN_ROOT = Path(__file__).resolve().parent.parent

_README = """Quota Timeline 내보내기

1. 이 ZIP을 풀면 '{viewer}'와 데스크탑 이름 폴더({host})가 나옵니다.
2. 다른 PC에서 내보낸 ZIP도 같은 폴더에 풀어 두면 데스크탑 폴더가 나란히 모입니다.
3. '{viewer}'를 브라우저로 열고 [폴더 선택]으로 이 폴더를 고르거나, 폴더/ZIP을 화면에 끌어다 놓으세요.
   (브라우저 보안상 HTML이 옆 폴더를 스스로 읽을 수 없어서 한 번 선택하는 단계가 필요합니다.)

구간: {start} ~ {end}
"""


def export_dir() -> Path:
    override = os.environ.get("SESSION_BRIDGE_EXPORT_DIR", "").strip()
    if override:
        return Path(override)
    downloads = Path(os.path.expanduser("~")) / "Downloads"
    return downloads if downloads.is_dir() else archive.get_archive_dir() / "exports"


def _stamp_ms(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=collector.KST).strftime("%Y%m%d-%H%M")


def export_zip(start_ms: int, end_ms: int, refresh: bool = True) -> dict[str, Any]:
    start_ms, end_ms = int(start_ms), int(end_ms)
    if end_ms <= start_ms:
        return {"error": "종료 시각이 시작 시각보다 늦어야 합니다."}
    if refresh:
        _refresh_sources()
    viewer = PLUGIN_ROOT / "ui" / "dist" / "viewer.html"
    if not viewer.exists():
        return {"error": f"오프라인 뷰어가 빌드되지 않았습니다: {viewer}"}

    data = build_range(start_ms, end_ms)
    host = data["host"]
    turns: dict[str, list[dict[str, Any]]] = {}
    total_turns = 0
    for s in data["sessions"]:
        tp = session_turns(s["app"], s["cid"], start_ms, end_ms, max_chars=EXPORT_MAX_TURN_CHARS, max_bytes=None)
        turns[s["key"]] = tp.get("turns") or []
        total_turns += len(turns[s["key"]])
    payload = {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "host": host,
        "exported_at": int(time.time() * 1000),
        "start": start_ms,
        "end": end_ms,
        "data": data,
        "turns": turns,
    }

    span = f"{_stamp_ms(start_ms)}_{_stamp_ms(end_ms)}"
    host_dir = collector._safe(host)
    out_dir = export_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    base = f"quota-export_{host_dir}_{span}"
    path = out_dir / f"{base}.zip"
    n = 2
    while path.exists():
        path = out_dir / f"{base}-{n}.zip"
        n += 1
    tmp = path.with_name(path.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr(VIEWER_NAME, viewer.read_bytes())
        zf.writestr(f"{host_dir}/export_{span}.json", json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        zf.writestr(
            "README.txt",
            _README.format(
                viewer=VIEWER_NAME,
                host=host_dir,
                start=datetime.fromtimestamp(start_ms / 1000, tz=collector.KST).strftime("%Y-%m-%d %H:%M"),
                end=datetime.fromtimestamp(end_ms / 1000, tz=collector.KST).strftime("%Y-%m-%d %H:%M"),
            ),
        )
    os.replace(tmp, path)
    return {
        "path": str(path),
        "dir": str(out_dir),
        "filename": path.name,
        "bytes": path.stat().st_size,
        "host": host,
        "sessions": len(data["sessions"]),
        "turns": total_turns,
        "start": start_ms,
        "end": end_ms,
    }


def reveal_export(path: str) -> dict[str, Any]:
    """Open the export folder in the desktop file manager (only paths inside the export folder)."""
    try:
        target = Path(path).resolve()
        base = export_dir().resolve()
    except OSError as exc:
        return {"error": str(exc)}
    if not target.exists() or (target != base and base not in target.parents):
        return {"error": "내보내기 폴더 안의 파일만 열 수 있습니다."}
    try:
        if os.name == "nt":
            subprocess.Popen(["explorer", f"/select,{target}"] if target.is_file() else ["explorer", str(target)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target.parent if target.is_file() else target)])
    except OSError as exc:
        return {"error": f"폴더를 열지 못했습니다: {exc}"}
    return {"ok": True, "path": str(target)}
