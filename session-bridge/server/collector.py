"""Background collectors for the session-bridge MCP server.

1. Quota sampler (default every 10 min): reads the 5-hour / weekly quota buckets for each
   model group from the local Antigravity language server, the same data the model picker
   shows, and appends them to a per-host JSONL + CSV log.
2. Antigravity conversation collector (default hourly): snapshots every local Antigravity
   conversation database verbatim (SQLite online backup) and keeps a readable transcript
   (User/Assistant turns with timestamps) per conversation.
3. External session sync (default hourly): runs the existing Claude Code / Codex verbatim
   archive sync, so those sessions are preserved even when the AI Sessions UI is not opened.

Everything is additive. Archived data is never deleted; when a live conversation shrinks or
is rewritten (rewind, edit), the previous archived copy is first moved to a history folder.

Quota is metered per Google account, so every PC logged into the same account sees the same
numbers. Point SESSION_BRIDGE_QUOTA_DIR at a synced folder (e.g. Google Drive) to merge the
logs of several PCs into one timeline; each host writes its own file, so they never conflict.
"""

from __future__ import annotations

import csv
import json
import os
import re
import socket
import sqlite3
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import archive
from locks import FileLock

KST = timezone(timedelta(hours=9))

QUOTA_RPC = "exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary"


def _env_int(name: str, default: int, minimum: int) -> int:
    try:
        value = int(os.environ.get(name, "").strip() or default)
    except ValueError:
        value = default
    return max(minimum, value)


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw not in ("0", "false", "off", "no")


QUOTA_INTERVAL_SEC = _env_int("SESSION_BRIDGE_QUOTA_INTERVAL_SEC", 600, 60)
# A quota sample identical to the previous one is still written at least this often.
QUOTA_HEARTBEAT_SEC = _env_int("SESSION_BRIDGE_QUOTA_HEARTBEAT_SEC", 3600, 300)
COLLECT_INTERVAL_SEC = _env_int("SESSION_BRIDGE_COLLECT_INTERVAL_SEC", 3600, 300)
QUOTA_FORCE_REFRESH = _env_flag("SESSION_BRIDGE_QUOTA_FORCE_REFRESH", True)
TICK_SEC = 30
STARTUP_DELAY_SEC = 5

CSV_FIELDS = [
    "ts",
    "host",
    "group",
    "bucket_id",
    "bucket",
    "kind",
    "window",
    "remaining_pct",
    "remaining_amount",
    "disabled",
    "reset_time",
]


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(tz=KST)


def _iso(dt: datetime | None = None) -> str:
    return (dt or _now()).isoformat(timespec="seconds")


def _stamp() -> str:
    return _now().strftime("%Y%m%d-%H%M%S")


def host_name() -> str:
    """Desktop name used in quota logs and exports; SESSION_BRIDGE_HOST_LABEL overrides the hostname."""
    label = os.environ.get("SESSION_BRIDGE_HOST_LABEL", "").strip()
    return label or socket.gethostname() or "unknown-host"


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() or c in ("-", "_", ".") else "_" for c in str(name))


def gemini_dir() -> Path:
    return Path(os.path.expanduser("~")) / ".gemini"


def quota_dir() -> Path:
    override = os.environ.get("SESSION_BRIDGE_QUOTA_DIR", "").strip()
    if override:
        return Path(override)
    return archive.get_archive_dir() / "quota"


def _state_dir() -> Path:
    return archive.get_archive_dir() / "state"


def _lock_dir() -> Path:
    return archive.get_archive_dir() / ".locks"


def _load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _atomic_write_json(path: Path, data: Any) -> None:
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2))


def log(msg: str) -> None:
    """Append to the collector log. Never writes to stdout (stdout is the MCP channel)."""
    try:
        d = archive.get_archive_dir() / "logs"
        d.mkdir(parents=True, exist_ok=True)
        p = d / "collector.log"
        if p.exists() and p.stat().st_size > 1_000_000:
            os.replace(p, d / "collector.log.1")
        with p.open("a", encoding="utf-8") as fp:
            fp.write(f"{_iso()} [{os.getpid()}] {msg}\n")
    except Exception:
        pass


def _norm_ts(value: Any) -> str:
    """RFC3339 (protojson Timestamp) -> KST ISO string."""
    if not value:
        return ""
    s = str(value).strip()
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        s = re.sub(r"(\.\d{6})\d+", r"\1", s)
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(KST).isoformat(timespec="seconds")
    except Exception:
        return s


def _parse_iso(value: str) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        return dt if dt.tzinfo else dt.replace(tzinfo=KST)
    except Exception:
        return None


def _fmt_delta(seconds: float) -> str:
    if seconds <= 0:
        return "지금"
    minutes = int(seconds // 60)
    days, rem = divmod(minutes, 60 * 24)
    hours, mins = divmod(rem, 60)
    if days:
        return f"{days}일 {hours}시간 후"
    if hours:
        return f"{hours}시간 {mins}분 후"
    return f"{mins}분 후"


# ---------------------------------------------------------------------------
# Antigravity language server access
# ---------------------------------------------------------------------------


def _pid_alive(pid: Any) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return True  # unknown -> let the HTTP request decide
    if pid <= 0:
        return True
    if os.name == "nt":
        # NOTE: never use os.kill(pid, 0) on Windows; it terminates the process.
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # access denied -> process exists
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def language_server_endpoints() -> list[dict[str, Any]]:
    """Candidate Antigravity language servers: env vars first, then live AGY Hub discovery files."""
    endpoints: list[dict[str, Any]] = []
    seen: set[str] = set()

    address = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if address and token:
        endpoints.append({"address": address, "csrf": token, "origin": "env"})
        seen.add(address)

    hubs: list[tuple[float, dict[str, Any]]] = []
    root = gemini_dir()
    if root.is_dir():
        for path in root.glob("*/daemon/hub_*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                mtime = path.stat().st_mtime
            except Exception:
                continue
            port = data.get("httpPort")
            csrf = data.get("csrfToken")
            if not port or not csrf or not _pid_alive(data.get("pid")):
                continue
            hubs.append(
                (
                    mtime,
                    {
                        "address": f"127.0.0.1:{int(port)}",
                        "csrf": str(csrf),
                        "origin": f"{path.parent.parent.name}/{path.name}",
                        "ls_version": str(data.get("lsVersion") or ""),
                    },
                )
            )
    hubs.sort(key=lambda item: item[0], reverse=True)
    for _, ep in hubs:
        if ep["address"] not in seen:
            seen.add(ep["address"])
            endpoints.append(ep)
    return endpoints


def call_language_server(ep: dict[str, Any], rpc: str, payload: dict[str, Any], timeout: float = 15.0) -> dict[str, Any]:
    url = f"http://{ep['address']}/{rpc}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": ep["csrf"],
            "x-codeium-csrf-token": ep["csrf"],
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # localhost: never via proxy
    with opener.open(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8")
    return json.loads(body) if body.strip() else {}


def fetch_quota_summary() -> dict[str, Any]:
    endpoints = language_server_endpoints()
    if not endpoints:
        return {"ok": False, "errors": ["Antigravity 언어 서버를 찾지 못했습니다 (Antigravity가 실행 중인지 확인하세요)."]}
    errors: list[str] = []
    payload = {"request": {}, "forceRefresh": QUOTA_FORCE_REFRESH}
    for ep in endpoints:
        try:
            data = call_language_server(ep, QUOTA_RPC, payload)
            return {
                "ok": True,
                "endpoint": ep["origin"],
                "ls_version": ep.get("ls_version", ""),
                "response": data,
            }
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            errors.append(f"{ep['origin']}: HTTP {exc.code} {detail}")
        except Exception as exc:  # connection refused, timeout, bad JSON ...
            errors.append(f"{ep['origin']}: {type(exc).__name__}: {exc}")
    return {"ok": False, "errors": errors}


# ---------------------------------------------------------------------------
# Quota parsing and logging
# ---------------------------------------------------------------------------


def classify_window(*texts: str) -> str:
    t = " ".join(x for x in texts if x).lower()
    if re.search(r"week|7\s*-?\s*day|\b7d\b|주간|주 단위", t):
        return "weekly"
    if re.search(r"\b5\s*-?\s*h|5\s*-?\s*hour|five[- ]hour|5\s*시간", t):
        return "5h"
    if re.search(r"daily|\bday\b|24\s*-?\s*h|일일|하루", t):
        return "daily"
    return ""


def _bucket_row(group: str, bucket: dict[str, Any]) -> dict[str, Any]:
    window = str(bucket.get("window") or bucket.get("refreshWindowLabel") or "")
    name = str(bucket.get("displayName") or "")
    frac = bucket.get("remainingFraction")
    amount = bucket.get("remainingAmount")
    bucket_id = str(bucket.get("bucketId") or "")
    # `window` ("5h" / "weekly") is authoritative. Descriptions are not used: a 5h bucket's
    # description can say "You have hit your weekly limit ...".
    kind = classify_window(window) or classify_window(bucket_id) or classify_window(name)
    return {
        "group": group,
        "bucket_id": bucket_id,
        "bucket": name,
        "kind": kind,
        "window": window,
        "remaining_fraction": float(frac) if isinstance(frac, (int, float)) else None,
        "remaining_amount": int(amount) if isinstance(amount, (int, str)) and str(amount).lstrip("-").isdigit() else None,
        "disabled": bool(bucket.get("disabled") or False),
        "reset_time": _norm_ts(bucket.get("resetTime")),
    }


def flatten_quota(resp: dict[str, Any]) -> list[dict[str, Any]]:
    inner = resp.get("response") if isinstance(resp.get("response"), dict) else resp
    rows: list[dict[str, Any]] = []
    for group in inner.get("groups") or []:
        if not isinstance(group, dict):
            continue
        gname = str(group.get("displayName") or group.get("description") or "")
        for bucket in group.get("buckets") or []:
            if isinstance(bucket, dict):
                rows.append(_bucket_row(gname, bucket))
    grouped_ids = {r["bucket_id"] for r in rows if r["bucket_id"]}
    for bucket in inner.get("buckets") or []:
        if isinstance(bucket, dict) and (not bucket.get("bucketId") or bucket.get("bucketId") not in grouped_ids):
            rows.append(_bucket_row("", bucket))
    return rows


def _quota_signature(rows: list[dict[str, Any]]) -> str:
    parts = []
    for r in rows:
        frac = r["remaining_fraction"]
        parts.append(
            f"{r['group']}|{r['bucket_id']}|{r['bucket']}|"
            f"{'' if frac is None else round(frac, 4)}|{r['remaining_amount']}|{r['disabled']}|{r['reset_time']}"
        )
    return "\n".join(sorted(parts))


def sample_quota(force_write: bool = False) -> dict[str, Any]:
    """Fetch the quota summary and append it to this host's log when it changed.

    Returns a compact dict: {ok, ts, host, written, rows, errors, ...}.
    """
    ts = _iso()
    host = host_name()
    res = fetch_quota_summary()
    out: dict[str, Any] = {"ok": res["ok"], "ts": ts, "host": host, "written": False}

    qdir = quota_dir()
    stem = f"quota_{_safe(host)}"
    lock = FileLock(_lock_dir() / f"{stem}.write.lock", stale_sec=120)
    if not lock.acquire(timeout=30):
        out["errors"] = ["quota log is busy (another session-bridge process is writing)"]
        return out
    try:
        last_path = qdir / f".{stem}.last.json"
        last = _load_json(last_path, {})
        now_epoch = time.time()

        if res["ok"]:
            response = res["response"]
            rows = flatten_quota(response)
            inner = response.get("response") if isinstance(response.get("response"), dict) else response
            out.update(
                {
                    "rows": rows,
                    "endpoint": res.get("endpoint", ""),
                    "ls_version": res.get("ls_version", ""),
                    "overage_enabled": bool((response.get("overageInfo") or {}).get("enabled", False)),
                    "description": str(inner.get("description") or ""),
                }
            )
            sig = _quota_signature(rows)
            due = (
                force_write
                or not last.get("ok")
                or last.get("sig") != sig
                or now_epoch - float(last.get("written_epoch") or 0) >= QUOTA_HEARTBEAT_SEC
            )
            if due:
                record = {
                    "ts": ts,
                    "host": host,
                    "ok": True,
                    "endpoint": out["endpoint"],
                    "ls_version": out["ls_version"],
                    "overage_enabled": out["overage_enabled"],
                    "buckets": rows,
                    "raw": response,
                }
                _append_jsonl(qdir / f"{stem}.jsonl", record)
                _append_csv(qdir / f"{stem}.csv", ts, host, rows)
                _atomic_write_json(last_path, {"ok": True, "sig": sig, "written_epoch": now_epoch, "ts": ts})
                out["written"] = True
        else:
            out["errors"] = res.get("errors", [])
            # Log failures only on state change or hourly, so a closed Antigravity does not spam the log.
            if force_write or last.get("ok", True) or now_epoch - float(last.get("written_epoch") or 0) >= QUOTA_HEARTBEAT_SEC:
                _append_jsonl(qdir / f"{stem}.jsonl", {"ts": ts, "host": host, "ok": False, "errors": out["errors"][:5]})
                _atomic_write_json(last_path, {"ok": False, "sig": "", "written_epoch": now_epoch, "ts": ts})
                out["written"] = True
    finally:
        lock.release()
    return out


def _append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fp:
        fp.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")


def _append_csv(path: Path, ts: str, host: str, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=CSV_FIELDS)
        if new_file:
            writer.writeheader()
        for r in rows:
            frac = r["remaining_fraction"]
            writer.writerow(
                {
                    "ts": ts,
                    "host": host,
                    "group": r["group"],
                    "bucket_id": r["bucket_id"],
                    "bucket": r["bucket"],
                    "kind": r["kind"],
                    "window": r["window"],
                    "remaining_pct": "" if frac is None else f"{frac * 100:.2f}",
                    "remaining_amount": "" if r["remaining_amount"] is None else r["remaining_amount"],
                    "disabled": int(r["disabled"]),
                    "reset_time": r["reset_time"],
                }
            )


def format_quota_sample(sample: dict[str, Any]) -> str:
    if not sample.get("ok"):
        errs = "\n".join(f"- {e}" for e in sample.get("errors", [])) or "- (원인 미상)"
        return f"Antigravity 할당량을 읽지 못했습니다 ({sample.get('ts')}, {sample.get('host')}).\n{errs}"
    now = _now()
    lines = [f"Antigravity 할당량 ({sample['ts']}, host={sample['host']}, LS {sample.get('ls_version') or '?'})"]
    current = ""
    for r in sample.get("rows", []):
        if r["group"] != current:
            current = r["group"]
            lines.append(f"\n[{current or '기타'}]")
        frac = r["remaining_fraction"]
        pct = "알 수 없음" if frac is None else f"{frac * 100:.1f}% 남음"
        reset = ""
        rdt = _parse_iso(r["reset_time"])
        if rdt:
            reset = f" · 리셋 {r['reset_time']} ({_fmt_delta((rdt - now).total_seconds())})"
        label = {"5h": "5시간 한도", "weekly": "주간 한도", "daily": "일일 한도"}.get(r["kind"]) or r["bucket"] or r["window"] or r["bucket_id"] or "bucket"
        disabled = " · 비활성(주간 한도 소진 시 5시간 한도는 적용 안 됨)" if r["disabled"] and r["kind"] == "5h" else (" · 비활성" if r["disabled"] else "")
        lines.append(f"- {label}: {pct}{reset}{disabled}")
    if sample.get("overage_enabled"):
        lines.append("\nAI 크레딧 초과 사용: 켜짐")
    lines.append("\n(기록됨)" if sample.get("written") else "\n(직전 기록과 같아 새 줄은 쓰지 않음)")
    return "\n".join(lines)


def load_quota_records(hours: float | None = None) -> list[dict[str, Any]]:
    """All successful quota records from every host file in the quota dir, oldest first."""
    qdir = quota_dir()
    cutoff = _now() - timedelta(hours=hours) if hours else None
    records: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    if not qdir.is_dir():
        return records
    for path in sorted(qdir.glob("quota_*.jsonl")):
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fp:
                for line in fp:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    if not rec.get("ok"):
                        continue
                    dt = _parse_iso(str(rec.get("ts") or ""))
                    if not dt or (cutoff and dt < cutoff):
                        continue
                    key = (str(rec.get("ts")), str(rec.get("host")))
                    if key in seen:
                        continue
                    seen.add(key)
                    rec["_dt"] = dt
                    records.append(rec)
        except OSError:
            continue
    records.sort(key=lambda r: r["_dt"])
    return records


def quota_report(hours: float = 168.0, max_gap_min: float = 90.0) -> dict[str, Any]:
    """Estimate, per model group, how many full 5-hour windows the weekly limit holds.

    For consecutive samples (from any host) no more than ``max_gap_min`` apart in which
    neither the 5h nor the weekly bucket went up (no refill in between), the drops are
    summed: m = sum(5h used) / sum(weekly used). m = 2 means the weekly limit is used up
    after two full 5-hour windows.
    """
    records = load_quota_records(hours)
    groups: dict[str, dict[str, Any]] = {}
    prev_by_group: dict[str, tuple[datetime, dict[str, float]]] = {}

    for rec in records:
        dt: datetime = rec["_dt"]
        by_group: dict[str, dict[str, Any]] = {}
        for b in rec.get("buckets") or []:
            g = b.get("group") or ""
            kind = b.get("kind") or ""
            # A disabled bucket (e.g. the 5h limit while the weekly limit is exhausted) reports 100%.
            if kind in ("5h", "weekly") and b.get("remaining_fraction") is not None and not b.get("disabled"):
                by_group.setdefault(g, {})[kind] = b
        for g, kinds in by_group.items():
            info = groups.setdefault(
                g,
                {"group": g, "pairs": 0, "used_5h": 0.0, "used_weekly": 0.0, "samples": 0, "latest": {}, "first_ts": rec["ts"]},
            )
            info["samples"] += 1
            info["latest"] = {k: {"remaining_fraction": v["remaining_fraction"], "reset_time": v.get("reset_time", "")} for k, v in kinds.items()}
            info["latest_ts"] = rec["ts"]
            cur = {k: float(v["remaining_fraction"]) for k, v in kinds.items()}
            prev = prev_by_group.get(g)
            if prev and "5h" in cur and "weekly" in cur and "5h" in prev[1] and "weekly" in prev[1]:
                gap_min = (dt - prev[0]).total_seconds() / 60.0
                d5 = prev[1]["5h"] - cur["5h"]
                dw = prev[1]["weekly"] - cur["weekly"]
                if 0 < gap_min <= max_gap_min and d5 >= 0 and dw >= 0 and (d5 > 0 or dw > 0):
                    info["pairs"] += 1
                    info["used_5h"] += d5
                    info["used_weekly"] += dw
            prev_by_group[g] = (dt, cur)

    for info in groups.values():
        if info["used_weekly"] > 0.0005 and info["used_5h"] > 0.0005:
            info["m_estimate"] = info["used_5h"] / info["used_weekly"]
        else:
            info["m_estimate"] = None
    hosts = sorted({str(r.get("host")) for r in records})
    return {
        "hours": hours,
        "records": len(records),
        "hosts": hosts,
        "first_ts": records[0]["ts"] if records else "",
        "last_ts": records[-1]["ts"] if records else "",
        "groups": list(groups.values()),
        "quota_dir": str(quota_dir()),
    }


def format_quota_report(rep: dict[str, Any]) -> str:
    lines = [
        f"할당량 기록 분석 (최근 {rep['hours']:g}시간, 기록 {rep['records']}건, PC: {', '.join(rep['hosts']) or '-'})",
        f"기간: {rep['first_ts'] or '-'} ~ {rep['last_ts'] or '-'}",
        f"기록 폴더: {rep['quota_dir']}",
    ]
    if not rep["groups"]:
        lines.append("\n5시간/주간 버킷이 함께 있는 기록이 아직 없습니다. Antigravity를 켠 채로 사용하면 10분 간격으로 쌓입니다.")
        return "\n".join(lines)
    for g in rep["groups"]:
        lines.append(f"\n[{g['group'] or '기타'}] 샘플 {g['samples']}개, 비교 구간 {g['pairs']}개")
        for kind, label in (("5h", "5시간"), ("weekly", "주간")):
            cur = g["latest"].get(kind)
            if cur:
                lines.append(f"- 현재 {label}: {cur['remaining_fraction'] * 100:.1f}% 남음 (리셋 {cur.get('reset_time') or '?'})")
        lines.append(f"- 누적 소모: 5시간 {g['used_5h'] * 100:.1f}%p, 주간 {g['used_weekly'] * 100:.1f}%p")
        m = g.get("m_estimate")
        if m:
            lines.append(f"- 추정 m (주간 한도 ≈ 5시간 창 m개 분량): {m:.2f}")
            lines.append(f"  → 5시간 창 하나를 다 쓰면 주간 한도 약 {100 / m:.1f}% 소모")
        else:
            lines.append("- 추정 m: 아직 계산할 만큼 소모 구간이 없습니다.")
    lines.append(
        "\n참고: 두 한도 모두 롤링 방식이라 오래된 사용분이 빠지며 조금씩 회복됩니다. "
        "회복이 보인 구간과 90분 넘게 비어 있는 구간은 빼고 계산하므로 m은 근사값입니다."
    )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Antigravity conversation collector
# ---------------------------------------------------------------------------


def _ro_uri(path: Path) -> str:
    return path.resolve().as_uri() + "?mode=ro"


def _open_ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(_ro_uri(path), uri=True, timeout=10.0)


def _main_stat(path: Path) -> tuple[int, int]:
    st = path.stat()
    return st.st_mtime_ns, st.st_size


def _sqlite_backup(src: Path, dst: Path, attempts: int = 3) -> None:
    """Consistent snapshot of a live Antigravity SQLite database (WAL mode).

    - In use (a -wal file exists): plain read-only open, which reads the WAL consistently.
    - Idle (no -wal): ``immutable=1``, so no -wal/-shm files are created in Antigravity's folder.
      Idle WAL databases are only written by a checkpoint, so the main file is re-checked
      after the copy and the snapshot is retried if it changed meanwhile.
    The copy is switched to rollback-journal mode so it never grows sidecar files itself.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    last_error: Exception | None = None
    for _ in range(max(1, attempts)):
        for p in (dst, dst.with_name(dst.name + "-wal"), dst.with_name(dst.name + "-shm"), dst.with_name(dst.name + "-journal")):
            if p.exists():
                p.unlink()
        idle = not src.with_name(src.name + "-wal").exists()
        before = _main_stat(src)
        uri = src.resolve().as_uri() + ("?mode=ro&immutable=1" if idle else "?mode=ro")
        try:
            s = sqlite3.connect(uri, uri=True, timeout=10.0)
            try:
                d = sqlite3.connect(str(dst))
                try:
                    s.backup(d)
                    d.execute("PRAGMA journal_mode=DELETE")
                finally:
                    d.close()
            finally:
                s.close()
        except sqlite3.Error as exc:
            last_error = exc
            time.sleep(0.5)
            continue
        if not idle or _main_stat(src) == before:
            return
        last_error = RuntimeError(f"{src.name} changed during snapshot")
        time.sleep(0.5)
    raise last_error or RuntimeError(f"snapshot failed: {src}")


def _file_sig(path: Path) -> str:
    parts = []
    for p in (path, path.with_name(path.name + "-wal")):
        try:
            st = p.stat()
            parts.append(f"{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            parts.append("-")
    return "|".join(parts)


def antigravity_app_dirs() -> list[Path]:
    override = os.environ.get("SESSION_BRIDGE_ANTIGRAVITY_DIRS", "").strip()
    if override:
        return [Path(p) for p in override.split(os.pathsep) if p.strip()]
    root = gemini_dir()
    out: list[Path] = []
    if root.is_dir():
        for d in sorted(root.iterdir()):
            if d.is_dir() and ((d / "conversation_summaries.db").exists() or (d / "conversations").is_dir()):
                out.append(d)
    return out


def _varint(buf: bytes, i: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        c = buf[i]
        i += 1
        result |= (c & 0x7F) << shift
        shift += 7
        if c < 0x80:
            return result, i


def _pb_fields(buf: bytes) -> dict[int, list[Any]]:
    """Minimal protobuf wire-format reader (top level only)."""
    fields: dict[int, list[Any]] = {}
    i = 0
    n = len(buf)
    while i < n:
        key, i = _varint(buf, i)
        fnum, wtype = key >> 3, key & 7
        if wtype == 0:
            val, i = _varint(buf, i)
        elif wtype == 1:
            val = buf[i : i + 8]
            i += 8
        elif wtype == 2:
            ln, i = _varint(buf, i)
            val = buf[i : i + ln]
            i += ln
        elif wtype == 5:
            val = buf[i : i + 4]
            i += 4
        else:
            break
        if i > n:
            break
        fields.setdefault(fnum, []).append(val)
    return fields


def _pb_timestamp(blob: bytes | None, field: int = 1) -> str:
    """Step metadata field 1 is a google.protobuf.Timestamp {1: seconds, 2: nanos}."""
    if not blob:
        return ""
    try:
        sub = _pb_fields(blob).get(field)
        if not sub or not isinstance(sub[0], (bytes, bytearray)):
            return ""
        ts = _pb_fields(bytes(sub[0]))
        seconds = ts.get(1, [0])[0]
        if not isinstance(seconds, int) or seconds <= 0:
            return ""
        return datetime.fromtimestamp(seconds, tz=KST).isoformat(timespec="seconds")
    except Exception:
        return ""


def _split_body(body: str | None, offsets: Any) -> list[tuple[int, str]]:
    if not body or not offsets:
        return []
    raw = offsets.decode("utf-8") if isinstance(offsets, (bytes, bytearray)) else str(offsets)
    try:
        arr = json.loads(raw)
    except Exception:
        return []
    pairs = sorted(((int(p[0]), int(p[1])) for p in arr if isinstance(p, list) and len(p) == 2), key=lambda p: p[1])
    data = body.encode("utf-8")
    out = []
    for k, (step, off) in enumerate(pairs):
        end = pairs[k + 1][1] if k + 1 < len(pairs) else len(data)
        out.append((step, data[off:end].decode("utf-8", errors="replace").strip()))
    return out


def _read_summaries(con: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    cols = [r[1] for r in con.execute("PRAGMA table_info(conversation_summaries)")]
    if not cols:
        return out
    for row in con.execute("SELECT * FROM conversation_summaries"):
        rec = dict(zip(cols, row))
        cid = str(rec.get("conversation_id") or "")
        if not cid:
            continue
        workspaces: list[str] = []
        try:
            for uri in json.loads(rec.get("workspace_uris") or "[]"):
                s = urllib.parse.unquote(str(uri))
                workspaces.append(s[len("file:///") :] if s.startswith("file:///") else s)
        except Exception:
            pass
        out[cid] = {
            "title": str(rec.get("title") or ""),
            "preview": str(rec.get("preview") or "")[:200],
            "workspaces": workspaces,
            "status": str(rec.get("status") or ""),
            "step_count": int(rec.get("step_count") or 0),
            "last_modified_time": _norm_ts(rec.get("last_modified_time")),
            "last_user_input_time": _norm_ts(rec.get("last_user_input_time")),
            "project_id": str(rec.get("project_id") or ""),
            "agent_name": str(rec.get("agent_name") or ""),
            "parent_conversation_id": str(rec.get("parent_conversation_id") or ""),
        }
    return out


# Fallback for conversations missing from Antigravity's search index (sub-agent runs):
# step_type -> (role, nested payload field path holding the plain text). Observed on
# language server 2.39.0, where it matched the search-index text exactly (272/272 turns).
_STEP_TEXT_FIELDS: dict[int, tuple[str, tuple[int, ...]]] = {
    14: ("user", (19, 2)),
    15: ("assistant", (20, 1)),
}


def _pb_path_string(blob: bytes | None, path: tuple[int, ...]) -> str:
    if not blob:
        return ""
    try:
        cur: bytes = bytes(blob)
        for fnum in path:
            vals = _pb_fields(cur).get(fnum)
            if not vals or not isinstance(vals[0], (bytes, bytearray)):
                return ""
            cur = bytes(vals[0])
        return cur.decode("utf-8").strip()
    except Exception:
        return ""


def _turns_from_steps(raw_db: Path) -> dict[int, tuple[str, str]]:
    texts: dict[int, tuple[str, str]] = {}
    try:
        con = _open_ro(raw_db)
        try:
            for idx, stype, payload in con.execute("SELECT idx, step_type, step_payload FROM steps ORDER BY idx"):
                spec = _STEP_TEXT_FIELDS.get(int(stype or 0))
                if not spec:
                    continue
                text = _pb_path_string(payload, spec[1])
                if text:
                    texts[int(idx)] = (spec[0], text)
        finally:
            con.close()
    except sqlite3.Error:
        pass
    return texts


def _build_turns(fts_con: sqlite3.Connection | None, cid: str, raw_db: Path) -> list[dict[str, Any]]:
    texts: dict[int, tuple[str, str]] = {}
    if fts_con is not None:
        try:
            rows = fts_con.execute(
                "SELECT user_body, user_step_byte_offsets, agent_body, agent_step_byte_offsets "
                "FROM conversations_fts WHERE conversation_id = ? AND chunk_index >= 0 ORDER BY chunk_index",
                (cid,),
            ).fetchall()
        except sqlite3.Error:
            rows = []
        for user_body, user_offs, agent_body, agent_offs in rows:
            for role, body, offs in (("user", user_body, user_offs), ("assistant", agent_body, agent_offs)):
                for step, text in _split_body(body, offs):
                    if text:
                        texts[step] = (role, text)
    if not texts:
        texts = _turns_from_steps(raw_db)
    if not texts:
        return []
    times: dict[int, str] = {}
    try:
        con = _open_ro(raw_db)
        try:
            for idx, md in con.execute("SELECT idx, metadata FROM steps"):
                times[int(idx)] = _pb_timestamp(md)
        finally:
            con.close()
    except sqlite3.Error:
        pass
    return [
        {"step": step, "role": role, "timestamp": times.get(step, ""), "content": text}
        for step, (role, text) in sorted(texts.items())
    ]


def _count_steps(db: Path) -> int:
    try:
        con = _open_ro(db)
        try:
            return int(con.execute("SELECT COUNT(*) FROM steps").fetchone()[0])
        finally:
            con.close()
    except sqlite3.Error:
        return 0


def _write_transcript(tdir: Path, cid: str, turns: list[dict[str, Any]]) -> str:
    path = tdir / f"{_safe(cid)}.jsonl"
    new_lines = [json.dumps(t, ensure_ascii=False, separators=(",", ":")) + "\n" for t in turns]
    if not new_lines:
        return "empty"  # never replace an archived transcript with nothing
    old_lines = path.read_text(encoding="utf-8").splitlines(keepends=True) if path.exists() else []
    if not old_lines:
        _atomic_write_text(path, "".join(new_lines))
        return "created"
    if new_lines[: len(old_lines)] == old_lines:
        if len(new_lines) == len(old_lines):
            return "unchanged"
        with path.open("a", encoding="utf-8") as fp:
            fp.writelines(new_lines[len(old_lines) :])
        return "appended"

    def _step(line: str) -> Any:
        try:
            return json.loads(line).get("step")
        except Exception:
            return None

    n = len(old_lines)
    if len(new_lines) >= n and new_lines[: n - 1] == old_lines[: n - 1] and _step(new_lines[n - 1]) == _step(old_lines[-1]):
        # Only the last turn grew (it was still being written at the previous collection).
        _atomic_write_text(path, "".join(new_lines))
        return "rewritten_last_turn"
    hist = tdir / "history" / f"{_safe(cid)}__{_stamp()}.jsonl"
    hist.parent.mkdir(parents=True, exist_ok=True)
    os.replace(path, hist)
    _atomic_write_text(path, "".join(new_lines))
    return "preserved_previous"


def _collect_app(app_dir: Path, dest: Path) -> dict[str, Any]:
    stats = {"conversations": 0, "raw_copied": 0, "raw_preserved": 0, "transcripts_changed": 0, "transcripts_preserved": 0, "missing": 0, "errors": []}
    manifest_path = dest / "manifest.json"
    manifest = _load_json(manifest_path, {"version": 1, "conversations": {}})
    convs: dict[str, dict[str, Any]] = manifest.setdefault("conversations", {})
    now = _iso()

    summaries: dict[str, dict[str, Any]] = {}
    fts_con: sqlite3.Connection | None = None
    live_summary_db = app_dir / "conversation_summaries.db"
    snap_summary_db = dest / "conversation_summaries.db"
    if live_summary_db.exists():
        sig = _file_sig(live_summary_db)
        if manifest.get("summaries_sig") != sig or not snap_summary_db.exists():
            tmp = dest / "conversation_summaries.db.tmp"
            _sqlite_backup(live_summary_db, tmp)
            os.replace(tmp, snap_summary_db)
            manifest["summaries_sig"] = sig
        fts_con = _open_ro(snap_summary_db)
        try:
            summaries = _read_summaries(fts_con)
        except sqlite3.Error as exc:
            stats["errors"].append(f"summaries: {exc}")

    live_ids: set[str] = set()
    try:
        conv_dir = app_dir / "conversations"
        for db in sorted(conv_dir.glob("*.db")) if conv_dir.is_dir() else []:
            cid = db.stem
            live_ids.add(cid)
            stats["conversations"] += 1
            entry = convs.get(cid, {})
            meta = summaries.get(cid, {})
            raw_path = dest / "raw" / f"{_safe(cid)}.db"
            try:
                sig = _file_sig(db)
                raw_changed = entry.get("raw_sig") != sig or not raw_path.exists()
                if raw_changed:
                    tmp = raw_path.with_name(raw_path.name + ".tmp")
                    _sqlite_backup(db, tmp)
                    steps = _count_steps(tmp)
                    prev_steps = entry.get("raw_steps")
                    if raw_path.exists() and isinstance(prev_steps, int) and steps < prev_steps:
                        hist = raw_path.parent / "history" / f"{raw_path.stem}__{_stamp()}.db"
                        hist.parent.mkdir(parents=True, exist_ok=True)
                        os.replace(raw_path, hist)
                        stats["raw_preserved"] += 1
                        log(f"antigravity {cid}: steps {prev_steps} -> {steps}, previous snapshot kept at {hist}")
                    os.replace(tmp, raw_path)
                    entry["raw_sig"] = sig
                    entry["raw_steps"] = steps
                    entry["last_changed_at"] = now
                    stats["raw_copied"] += 1

                tpath = dest / "transcripts" / f"{_safe(cid)}.jsonl"
                if raw_changed or entry.get("summary_modified") != meta.get("last_modified_time") or not tpath.exists():
                    turns = _build_turns(fts_con, cid, raw_path)
                    status = _write_transcript(dest / "transcripts", cid, turns)
                    if status not in ("unchanged", "empty"):
                        stats["transcripts_changed"] += 1
                    if status == "preserved_previous":
                        stats["transcripts_preserved"] += 1
                    if turns:
                        entry["transcript_turns"] = len(turns)
                    entry["summary_modified"] = meta.get("last_modified_time", "")

                entry.update({k: v for k, v in meta.items() if k != "preview"})
                entry.setdefault("first_collected_at", now)
                entry.update(
                    {
                        "raw_file": f"raw/{_safe(cid)}.db",
                        "transcript_file": f"transcripts/{_safe(cid)}.jsonl",
                        "live_status": "live",
                        "last_collected_at": now,
                    }
                )
                convs[cid] = entry
            except Exception as exc:
                stats["errors"].append(f"{cid}: {type(exc).__name__}: {exc}")
                log(f"antigravity {cid} failed: {traceback.format_exc()}")
    finally:
        if fts_con is not None:
            fts_con.close()

    for cid, entry in convs.items():
        if cid not in live_ids:
            stats["missing"] += 1
            if entry.get("live_status") != "live_missing":
                entry["live_status"] = "live_missing"
                entry["missing_since"] = now
    manifest["app_dir"] = str(app_dir)
    manifest["last_run_at"] = now
    _atomic_write_json(manifest_path, manifest)
    return stats


def collect_antigravity() -> dict[str, Any]:
    root = archive.get_archive_dir() / "antigravity"
    total: dict[str, Any] = {"apps": [], "conversations": 0, "raw_copied": 0, "raw_preserved": 0, "transcripts_changed": 0, "transcripts_preserved": 0, "missing": 0, "errors": []}
    for app_dir in antigravity_app_dirs():
        try:
            st = _collect_app(app_dir, root / _safe(app_dir.name))
        except Exception as exc:
            total["errors"].append(f"{app_dir.name}: {type(exc).__name__}: {exc}")
            log(f"antigravity app {app_dir} failed: {traceback.format_exc()}")
            continue
        total["apps"].append(app_dir.name)
        for k in ("conversations", "raw_copied", "raw_preserved", "transcripts_changed", "transcripts_preserved", "missing"):
            total[k] += st[k]
        total["errors"].extend(f"{app_dir.name}/{e}" for e in st["errors"])
    total["errors"] = total["errors"][:20]
    return total


def sync_external() -> dict[str, Any]:
    archive.sync_archive()
    stats = archive.get_archive_stats()
    return {"sessions": stats["counts"]["total"], "bytes": stats["total_bytes"]}


# ---------------------------------------------------------------------------
# Scheduling
# ---------------------------------------------------------------------------

TASKS: dict[str, tuple[Callable[[], int], Callable[[], dict[str, Any]]]] = {
    "quota": (lambda: QUOTA_INTERVAL_SEC, lambda: _compact_quota(sample_quota())),
    "antigravity": (lambda: COLLECT_INTERVAL_SEC, collect_antigravity),
    "external": (lambda: COLLECT_INTERVAL_SEC, sync_external),
}


def _compact_quota(sample: dict[str, Any]) -> dict[str, Any]:
    out = {"ok": sample.get("ok"), "written": sample.get("written"), "buckets": len(sample.get("rows") or [])}
    if sample.get("errors"):
        out["errors"] = sample["errors"][:3]
    return out


def run_task(name: str, force: bool = False) -> dict[str, Any] | None:
    """Run a task if it is due (or forced). Returns its result, or None when skipped."""
    interval_fn, fn = TASKS[name]
    lock = FileLock(_lock_dir() / f"task_{name}.lock", stale_sec=max(900, interval_fn()))
    if not lock.acquire(timeout=0 if not force else 120):
        return None
    try:
        state_path = _state_dir() / f"{name}.json"
        state = _load_json(state_path, {})
        if not force and time.time() - float(state.get("last_run") or 0) < interval_fn() - 5:
            return None
        started = time.time()
        state.update({"last_run": started, "last_run_at": _iso(), "host": host_name(), "pid": os.getpid()})
        _atomic_write_json(state_path, state)
        try:
            result = fn()
            state.update({"last_ok_at": _iso(), "last_result": result, "last_error": "", "duration_sec": round(time.time() - started, 2)})
        except Exception as exc:
            result = {"error": f"{type(exc).__name__}: {exc}"}
            state.update({"last_error": result["error"], "last_error_at": _iso()})
            log(f"task {name} failed: {traceback.format_exc()}")
        _atomic_write_json(state_path, state)
        return result
    finally:
        lock.release()


_BG_STARTED = False
_BG_GUARD = threading.Lock()


def background_enabled() -> bool:
    return _env_flag("SESSION_BRIDGE_BACKGROUND", True)


def start_background() -> bool:
    """Start the background scheduler thread once per process."""
    global _BG_STARTED
    if not background_enabled():
        return False
    with _BG_GUARD:
        if _BG_STARTED:
            return True
        _BG_STARTED = True
    thread = threading.Thread(target=_loop, name="session-bridge-collector", daemon=True)
    thread.start()
    return True


def _loop() -> None:
    log(f"background collector started (host={host_name()}, quota every {QUOTA_INTERVAL_SEC}s, collect every {COLLECT_INTERVAL_SEC}s)")
    time.sleep(STARTUP_DELAY_SEC)
    while True:
        for name in TASKS:
            try:
                run_task(name)
            except Exception:
                log(f"scheduler error in {name}: {traceback.format_exc()}")
        time.sleep(TICK_SEC)


def collector_status() -> dict[str, Any]:
    root = archive.get_archive_dir()
    tasks = {name: _load_json(_state_dir() / f"{name}.json", {}) for name in TASKS}
    qdir = quota_dir()
    quota_files = []
    if qdir.is_dir():
        for p in sorted(qdir.glob("quota_*.*")):
            try:
                quota_files.append({"file": p.name, "bytes": p.stat().st_size})
            except OSError:
                pass
    apps = {}
    ag_root = root / "antigravity"
    if ag_root.is_dir():
        for d in sorted(ag_root.iterdir()):
            m = _load_json(d / "manifest.json", {})
            convs = m.get("conversations") or {}
            apps[d.name] = {
                "conversations": len(convs),
                "live_missing": sum(1 for c in convs.values() if c.get("live_status") == "live_missing"),
                "last_run_at": m.get("last_run_at", ""),
            }
    return {
        "host": host_name(),
        "pid": os.getpid(),
        "background_enabled": background_enabled(),
        "intervals_sec": {"quota": QUOTA_INTERVAL_SEC, "antigravity": COLLECT_INTERVAL_SEC, "external": COLLECT_INTERVAL_SEC},
        "archive_dir": str(root),
        "quota_dir": str(qdir),
        "quota_files": quota_files,
        "antigravity": apps,
        "tasks": tasks,
    }


def format_collector_status(st: dict[str, Any]) -> str:
    lines = [
        f"session-bridge 백그라운드 수집 상태 (host={st['host']}, pid={st['pid']}, 자동 수집 {'켜짐' if st['background_enabled'] else '꺼짐'})",
        f"보관 폴더: {st['archive_dir']}",
        f"할당량 기록 폴더: {st['quota_dir']}",
        f"주기: 할당량 {st['intervals_sec']['quota'] // 60}분, 대화 수집 {st['intervals_sec']['antigravity'] // 60}분",
    ]
    labels = {"quota": "할당량 기록", "antigravity": "Antigravity 대화 수집", "external": "Claude/Codex 보관"}
    for name, label in labels.items():
        t = st["tasks"].get(name) or {}
        res = t.get("last_result")
        err = f" · 오류: {t['last_error']}" if t.get("last_error") else ""
        lines.append(f"- {label}: 마지막 실행 {t.get('last_run_at') or '없음'} (host {t.get('host') or '-'}){err}")
        if res:
            lines.append(f"    결과: {json.dumps(res, ensure_ascii=False)[:300]}")
    for app, info in st["antigravity"].items():
        lines.append(f"- 보관된 Antigravity 대화 [{app}]: {info['conversations']}개 (원본 삭제됨 {info['live_missing']}개), 마지막 수집 {info['last_run_at'] or '-'}")
    if st["quota_files"]:
        lines.append("- 할당량 기록 파일: " + ", ".join(f"{f['file']} ({f['bytes']:,}B)" for f in st["quota_files"]))
    return "\n".join(lines)
