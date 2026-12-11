// Shared Quota Timeline UI: used by quota.ts (inside Antigravity, live data from the MCP server)
// and viewer.ts (offline viewer that merges exported data of several desktops).

// [t, h5 remaining, weekly remaining, h5 disabled, h5 reset, weekly reset]
export type Sample = [number, number | null, number | null, number, number | null, number | null];

export interface Group {
  name: string;
  samples: Sample[];
  windows: [number, number][];
  drops: [number, number, number][]; // [bin, d5h, dweekly]
}

export interface Session {
  key: string;
  host: string;
  app: string;
  cid: string;
  title: string;
  parent: string;
  parent_title: string;
  workspace: string;
  live_status: string;
  bins: [number, number, number, number, number][]; // [bin, userChars, agentChars, userTurns, agentTurns]
  gens: [number, number][]; // [t, modelIndex]
}

export interface Dashboard {
  generated_at: number;
  start: number;
  end: number;
  hours: number;
  host?: string;
  hosts?: string[];
  bin_ms: number;
  groups: Group[];
  quota_hosts: string[];
  models: string[];
  sessions: Session[];
  quota_dir?: string;
  error?: string;
}

export interface Turn {
  step: number;
  role: "user" | "assistant";
  ts: number | null;
  chars: number;
  content: string;
  model: string;
}

export interface TurnsPayload {
  app: string;
  cid: string;
  host?: string;
  title: string;
  workspace: string;
  start: number | null;
  end: number | null;
  turns: Turn[];
  omitted: number;
  error?: string;
}

export interface ExportResult {
  path: string;
  dir: string;
  filename: string;
  bytes: number;
  host: string;
  sessions: number;
  turns: number;
  download_url?: string;
  error?: string;
}

export interface DataSource {
  mode: "live" | "viewer";
  fetchDashboard?(hours: number, refresh: boolean): Promise<Dashboard | null>;
  fetchTurns(s: Session, a: number, b: number): Promise<TurnsPayload>;
  exportZip?(a: number, b: number): Promise<ExportResult>;
  reveal?(path: string): Promise<boolean>;
}

interface Agg {
  s: Session;
  uc: number;
  ac: number;
  ut: number;
  at: number;
  first: number;
  last: number;
  models: Map<number, number>;
  calls: number;
}

const GAP_MS = 90 * 60 * 1000;
const FIVE_H_MS = 5 * 3600 * 1000;
const WINDOW_TOL_MS = 2 * 60 * 1000;
const RANGES = [
  { hours: 6, label: "6시간" },
  { hours: 24, label: "24시간" },
  { hours: 72, label: "3일" },
  { hours: 168, label: "7일" },
];
// no red: red is reserved for the 5-hour quota
const HOST_COLORS = ["#0969da", "#1a7f37", "#bf8700", "#8250df", "#1b7c83", "#953800", "#6639ba", "#57606a"];

let src: DataSource;

const state = {
  data: null as Dashboard | null,
  hours: 24,
  group: "",
  sel: null as [number, number] | null,
  selLabel: "",
  selectedKey: "",
  turns: new Map<string, TurnsPayload>(),
  loading: false,
  turnsLoading: false,
  turnsError: "",
  hostColors: new Map<string, string>(),
};

const geom = { x0: 0, x1: 1, start: 0, end: 1 };

// ---------------------------------------------------------------------------
// helpers
// ---------------------------------------------------------------------------

export function el<T extends HTMLElement>(id: string): T {
  const node = document.getElementById(id);
  if (!node) throw new Error(`Missing element #${id}`);
  return node as T;
}

export function esc(str: string): string {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function pad(n: number): string {
  return n < 10 ? `0${n}` : String(n);
}

export function fmtTime(ms: number): string {
  const d = new Date(ms);
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function fmtDateTime(ms: number): string {
  const d = new Date(ms);
  return `${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function fmtRange(a: number, b: number): string {
  const sameDay = new Date(a).toDateString() === new Date(b).toDateString();
  return sameDay ? `${fmtDateTime(a)} ~ ${fmtTime(b)}` : `${fmtDateTime(a)} ~ ${fmtDateTime(b)}`;
}

export function fmtChars(n: number): string {
  if (n >= 10000) return `${(n / 10000).toFixed(n >= 100000 ? 0 : 1)}만자`;
  return `${n.toLocaleString()}자`;
}

function fmtBytes(n: number): string {
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)}MB`;
  return `${Math.max(1, Math.round(n / 1024))}KB`;
}

function fmtPct(v: number | null | undefined): string {
  return v == null ? "-" : `${(v * 100).toFixed(1)}%`;
}

function toLocalInput(ms: number): string {
  const d = new Date(ms);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function formatMessageHtml(text: string): string {
  const blocks: string[] = [];
  const fenceRe = /```([a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  const inline = (segment: string): string =>
    esc(segment)
      .replace(/`([^`\n]+)`/g, '<code class="inline-code">$1</code>')
      .replace(/\n/g, "<br />");
  while ((match = fenceRe.exec(text)) !== null) {
    if (match.index > lastIndex) blocks.push(inline(text.slice(lastIndex, match.index)));
    const lang = match[1] ? `<div class="code-lang">${esc(match[1])}</div>` : "";
    blocks.push(`<pre class="code-block">${lang}<code>${esc(match[2].replace(/\n$/, ""))}</code></pre>`);
    lastIndex = fenceRe.lastIndex;
  }
  if (lastIndex < text.length) blocks.push(inline(text.slice(lastIndex)));
  return blocks.join("");
}

function modelLabel(key: string): string {
  const [model, effort] = key.split("|");
  return effort ? `${model} · ${effort}` : model;
}

let toastTimer: number | undefined;
export function toast(msg: string, isError = false): void {
  const t = el<HTMLDivElement>("toast");
  t.textContent = msg;
  t.className = isError ? "toast toast-error" : "toast";
  t.hidden = false;
  if (toastTimer) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => (t.hidden = true), 3500);
}

async function copyText(text: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
  }
}

function currentGroup(): Group | undefined {
  const d = state.data;
  if (!d) return undefined;
  return d.groups.find((g) => g.name === state.group) || d.groups[0];
}

function viewRange(): [number, number] {
  const d = state.data;
  if (!d) return [0, 1];
  return state.sel ?? [d.start, d.end];
}

function hostsOf(d: Dashboard): string[] {
  const set = new Set<string>(d.hosts ?? []);
  for (const s of d.sessions) set.add(s.host);
  return [...set].filter(Boolean).sort();
}

function hostColor(host: string): string {
  return state.hostColors.get(host) || HOST_COLORS[0];
}

function hostBadge(host: string): string {
  if (!host) return "";
  const c = hostColor(host);
  return `<span class="badge badge-host" style="color:${c};border-color:${c}">${esc(host)}</span>`;
}

// ---------------------------------------------------------------------------
// quota math shared with the offline viewer (same rules as server/dashboard.py)
// ---------------------------------------------------------------------------

export function computeWindows(samples: Sample[]): [number, number][] {
  const out: [number, number][] = [];
  for (const s of samples) {
    const h5 = s[1];
    const reset = s[4];
    if (h5 == null || reset == null || h5 >= 0.9999) continue;
    if (out.some((w) => Math.abs(w[1] - reset) <= WINDOW_TOL_MS)) continue;
    out.push([reset - FIVE_H_MS, reset]);
  }
  return out.sort((a, b) => a[0] - b[0]);
}

export function computeDrops(samples: Sample[], binMs: number): [number, number, number][] {
  const acc = new Map<number, [number, number]>();
  let prev: Sample | null = null;
  for (const s of samples) {
    if (prev && s[0] - prev[0] > 0 && s[0] - prev[0] <= GAP_MS) {
      let d5 = 0;
      if (s[1] != null && prev[1] != null) {
        const same = s[4] != null && prev[4] != null && Math.abs(s[4] - prev[4]) <= WINDOW_TOL_MS;
        if (same || s[4] == null || prev[4] == null) d5 = Math.max(0, prev[1] - s[1]);
        else if (s[4] - FIVE_H_MS > prev[0]) d5 = Math.max(0, 1 - s[1]);
      } else if (s[1] != null && prev[1] == null && s[4] != null && s[4] - FIVE_H_MS > prev[0]) {
        d5 = Math.max(0, 1 - s[1]);
      }
      const dw = s[2] != null && prev[2] != null ? Math.max(0, prev[2] - s[2]) : 0;
      if (d5 > 0 || dw > 0) {
        const b = s[0] - (s[0] % binMs);
        const cur = acc.get(b) || [0, 0];
        cur[0] += d5;
        cur[1] += dw;
        acc.set(b, cur);
      }
    }
    prev = s;
  }
  return [...acc.entries()].sort((a, b) => a[0] - b[0]).map(([b, v]) => [b, v[0], v[1]]);
}

// per-bin conversation volume by desktop: bin -> host -> [userChars, agentChars]
function activityByHost(d: Dashboard): Map<number, Map<string, [number, number]>> {
  const out = new Map<number, Map<string, [number, number]>>();
  for (const s of d.sessions) {
    for (const [b, uc, ac] of s.bins) {
      if (b < d.start - d.bin_ms || b > d.end) continue;
      const byHost = out.get(b) || new Map<string, [number, number]>();
      const cur = byHost.get(s.host) || [0, 0];
      cur[0] += uc;
      cur[1] += ac;
      byHost.set(s.host, cur);
      out.set(b, byHost);
    }
  }
  return out;
}

// ---------------------------------------------------------------------------
// chart
// ---------------------------------------------------------------------------

function renderChart(): void {
  const host = el<HTMLDivElement>("chart");
  const d = state.data;
  if (!d) {
    host.innerHTML = `<div class="empty-state">${state.loading ? "불러오는 중..." : "데이터가 없습니다."}</div>`;
    return;
  }
  const g = currentGroup();
  const hosts = hostsOf(d);
  const multi = hosts.length > 1;
  const W = Math.max(320, host.clientWidth);
  const L = 56;
  const R = 14;
  // Three separate panels of the same height: ① remaining quota ② used per 10 min ③ conversation volume
  const LANE_H = 120;
  const TITLE_H = 20;
  const GAP = 14;
  const STRIP = 18; // row for the "5h 시작" labels
  const lanes = [0, 1, 2].map((i) => {
    const top = STRIP + i * (TITLE_H + LANE_H + GAP) + TITLE_H;
    return { top, h: LANE_H, bottom: top + LANE_H };
  });
  const [lane1, lane2, lane3] = lanes;
  const axisY = lane3.bottom + 16;
  const H = lane3.bottom + 24;
  const x0 = L;
  const x1 = W - R;
  const span = Math.max(1, d.end - d.start);
  const X = (t: number): number => x0 + ((t - d.start) / span) * (x1 - x0);
  Object.assign(geom, { x0, x1, start: d.start, end: d.end });
  const parts: string[] = [];
  const shortChars = (n: number): string =>
    n >= 10000 ? `${(n / 10000).toFixed(n >= 100000 ? 0 : 1)}만` : n.toLocaleString();

  for (const ln of lanes) {
    parts.push(`<rect class="lane-frame" x="${x0}" y="${ln.top}" width="${x1 - x0}" height="${ln.h}" />`);
  }

  // 5h windows: red translucent background in every panel while the 5-hour timer runs
  let labelEnd = -Infinity;
  for (const [ws, we] of g?.windows ?? []) {
    if (we < d.start || ws > d.end) continue;
    const a = X(Math.max(ws, d.start));
    const b = X(Math.min(we, d.end));
    for (const ln of lanes) {
      parts.push(`<rect class="band" x="${a}" y="${ln.top}" width="${Math.max(1, b - a)}" height="${ln.h}" />`);
    }
    if (ws >= d.start) {
      parts.push(`<line class="band-start" x1="${a}" x2="${a}" y1="${STRIP - 4}" y2="${lane3.bottom}" />`);
    }
    const live = we > Date.now() && we > d.end;
    const label = (ws >= d.start ? `5h 시작 ${fmtTime(ws)}` : `5h 세션`) + (live ? ` · 진행 중 (리셋 ${fmtTime(we)})` : ` ~ ${fmtTime(we)}`);
    const short = `5h ${fmtTime(ws >= d.start ? ws : we)}`;
    for (const text of [label, short]) {
      const approxW = text.length * 6.5;
      const anchorEnd = a + 3 + approxW > x1;
      const left = anchorEnd ? x1 - 2 - approxW : a + 3;
      if (left < labelEnd + 6) continue; // would overlap the previous label; the tooltip has the details
      parts.push(
        `<text class="band-label" text-anchor="${anchorEnd ? "end" : "start"}" x="${anchorEnd ? x1 - 2 : a + 3}" y="${STRIP - 6}">${text}</text>`,
      );
      labelEnd = left + approxW;
      break;
    }
  }

  // ① remaining quota
  parts.push(`<text class="lane-title" x="${x0}" y="${lane1.top - 6}">① 한도 잔량 (%)</text>`);
  for (const p of [0, 0.25, 0.5, 0.75, 1]) {
    const y = lane1.top + lane1.h * (1 - p);
    parts.push(`<line class="grid" x1="${x0}" x2="${x1}" y1="${y}" y2="${y}" />`);
    parts.push(`<text class="axis" text-anchor="end" x="${x0 - 6}" y="${y + 4}">${p * 100}%</text>`);
  }
  const Y1 = (v: number): number => lane1.top + lane1.h * (1 - Math.max(0, Math.min(1, v)));
  const linePath = (idx: 1 | 2): string => {
    let path = "";
    let prevT = -Infinity;
    for (const s of g?.samples ?? []) {
      const v = s[idx];
      if (v == null) {
        prevT = -Infinity;
        continue;
      }
      if (s[0] < d.start - GAP_MS || s[0] > d.end + GAP_MS) continue;
      const cmd = s[0] - prevT > GAP_MS ? "M" : "L";
      path += `${cmd}${X(Math.min(Math.max(s[0], d.start), d.end)).toFixed(1)},${Y1(v).toFixed(1)}`;
      prevT = s[0];
    }
    return path;
  };
  const p5 = linePath(1);
  const pw = linePath(2);
  if (pw) parts.push(`<path class="line-weekly" d="${pw}" />`);
  if (p5) parts.push(`<path class="line-5h" d="${p5}" />`);
  for (const s of g?.samples ?? []) {
    if (s[0] < d.start || s[0] > d.end) continue;
    if (s[1] != null) parts.push(`<circle class="dot-5h" cx="${X(s[0])}" cy="${Y1(s[1])}" r="1.8" />`);
  }
  if (!g || g.samples.length === 0) {
    parts.push(`<text class="axis" x="${(x0 + x1) / 2}" y="${lane1.top + lane1.h / 2}" text-anchor="middle">이 구간의 할당량 기록이 없습니다 (Antigravity를 켜 두면 10분마다 쌓입니다)</text>`);
  }

  // ② quota used per 10 minutes
  const binW = Math.max(1, (d.bin_ms / span) * (x1 - x0) - 1);
  const drops = (g?.drops ?? []).filter((r) => r[0] >= d.start - d.bin_ms && r[0] <= d.end);
  const maxDrop = Math.max(0.01, ...drops.map((r) => Math.max(r[1], r[2])));
  parts.push(`<text class="lane-title" x="${x0}" y="${lane2.top - 6}">② 10분 소모량 (%p) <tspan class="lane-sub">빨강 5시간 · 파랑 주간</tspan></text>`);
  for (const p of [0, 0.5, 1]) {
    const y = lane2.top + lane2.h * (1 - p);
    const v = maxDrop * p * 100;
    parts.push(`<line class="grid" x1="${x0}" x2="${x1}" y1="${y}" y2="${y}" />`);
    parts.push(`<text class="axis" text-anchor="end" x="${x0 - 6}" y="${y + 4}">${v.toFixed(v >= 10 || v === 0 ? 0 : 1)}%p</text>`);
  }
  for (const [b, d5, dw] of drops) {
    const bx = Math.max(x0, X(b));
    const bw = Math.max(0.5, Math.min(binW, x1 - bx)); // the current bin must not spill past the panel
    if (d5 > 0) {
      const h = (d5 / maxDrop) * lane2.h;
      parts.push(`<rect class="bar-5h" x="${bx}" y="${lane2.bottom - h}" width="${bw}" height="${h}" />`);
    }
    if (dw > 0) {
      const h = (dw / maxDrop) * lane2.h;
      parts.push(`<rect class="bar-weekly" x="${bx + bw * 0.25}" y="${lane2.bottom - h}" width="${Math.max(0.5, bw * 0.5)}" height="${h}" />`);
    }
  }

  // ③ conversation volume per 10 minutes (sqrt scale); stacked by desktop when several are loaded
  const act = activityByHost(d);
  let maxAct = 1;
  for (const byHost of act.values()) {
    let total = 0;
    for (const [uc, ac] of byHost.values()) total += uc + ac;
    maxAct = Math.max(maxAct, total);
  }
  const legend = multi
    ? hosts.map((h) => `<tspan fill="${hostColor(h)}" font-weight="600">  ■ ${esc(h)}</tspan>`).join("")
    : `<tspan class="lane-sub">파랑 입력 · 회색 출력</tspan>`;
  parts.push(`<text class="lane-title" x="${x0}" y="${lane3.top - 6}">③ 대화량 (글자, 제곱근 축) ${legend}</text>`);
  for (const p of [0, 0.5, 1]) {
    const y = lane3.top + lane3.h * (1 - p);
    parts.push(`<line class="grid" x1="${x0}" x2="${x1}" y1="${y}" y2="${y}" />`);
    parts.push(`<text class="axis" text-anchor="end" x="${x0 - 6}" y="${y + 4}">${shortChars(Math.round(maxAct * p * p))}</text>`);
  }
  const H3 = (v: number): number => (v > 0 ? Math.max(1.5, Math.sqrt(v / maxAct) * lane3.h) : 0);
  for (const [b, byHost] of act) {
    let total = 0;
    let user = 0;
    for (const [uc, ac] of byHost.values()) {
      total += uc + ac;
      user += uc;
    }
    if (total <= 0) continue;
    const bx = Math.max(x0, X(b));
    const bw = Math.max(0.5, Math.min(binW, x1 - bx));
    const hTotal = H3(total);
    if (multi) {
      let y = lane3.bottom;
      for (const h of hosts) {
        const v = byHost.get(h);
        if (!v) continue;
        const seg = hTotal * ((v[0] + v[1]) / total);
        y -= seg;
        parts.push(`<rect x="${bx}" y="${y}" width="${bw}" height="${seg}" fill="${hostColor(h)}" opacity="0.8" />`);
      }
    } else {
      const hu = user > 0 ? hTotal * (user / total) : 0;
      parts.push(`<rect class="bar-agent" x="${bx}" y="${lane3.bottom - hTotal}" width="${bw}" height="${hTotal}" />`);
      if (hu > 0.5) parts.push(`<rect class="bar-user" x="${bx}" y="${lane3.bottom - hu}" width="${bw}" height="${hu}" />`);
    }
  }

  // x axis
  const hours = span / 3_600_000;
  const stepH = hours <= 6 ? 1 : hours <= 24 ? 3 : hours <= 72 ? 12 : hours <= 240 ? 24 : 72;
  const first = new Date(d.start);
  first.setMinutes(0, 0, 0);
  for (let t = first.getTime(); t <= d.end; t += 3600_000) {
    const dt = new Date(t);
    if (t < d.start || dt.getHours() % stepH !== 0) continue;
    if (stepH >= 24 && dt.getHours() !== 0) continue;
    const x = X(t);
    const label = dt.getHours() === 0 ? `${dt.getMonth() + 1}/${dt.getDate()}` : fmtTime(t);
    parts.push(`<line class="tick" x1="${x}" x2="${x}" y1="${lane3.bottom}" y2="${lane3.bottom + 4}" />`);
    parts.push(`<text class="axis" text-anchor="middle" x="${x}" y="${axisY}">${label}</text>`);
  }
  if (src.mode === "live") {
    for (const ln of lanes) parts.push(`<line class="now" x1="${X(d.end)}" x2="${X(d.end)}" y1="${ln.top}" y2="${ln.bottom}" />`);
  }

  // selection (per panel)
  if (state.sel) {
    const a = X(Math.max(state.sel[0], d.start));
    const b = X(Math.min(state.sel[1], d.end));
    for (const ln of lanes) {
      parts.push(`<rect class="sel" x="${a}" y="${ln.top}" width="${Math.max(2, b - a)}" height="${ln.h}" />`);
    }
  }
  parts.push(`<rect id="drag-rect" class="sel sel-drag" x="0" y="${lane1.top}" width="0" height="${lane3.bottom - lane1.top}" visibility="hidden" />`);
  parts.push(`<line id="cross" class="cross" x1="0" x2="0" y1="${lane1.top}" y2="${lane3.bottom}" visibility="hidden" />`);
  parts.push(`<rect id="hit" class="hit" x="${x0}" y="${lane1.top}" width="${x1 - x0}" height="${lane3.bottom - lane1.top}" />`);

  host.innerHTML = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg">${parts.join("")}</svg>`;
  wireChartEvents();
}

function tAt(clientX: number): number {
  const svg = el<HTMLDivElement>("chart").querySelector("svg");
  if (!svg) return 0;
  const rect = svg.getBoundingClientRect();
  const x = Math.max(geom.x0, Math.min(geom.x1, clientX - rect.left));
  return geom.start + ((x - geom.x0) / (geom.x1 - geom.x0)) * (geom.end - geom.start);
}

function xAt(t: number): number {
  return geom.x0 + ((t - geom.start) / (geom.end - geom.start)) * (geom.x1 - geom.x0);
}

function wireChartEvents(): void {
  const hit = document.getElementById("hit");
  const drag = document.getElementById("drag-rect");
  const cross = document.getElementById("cross");
  if (!hit || !drag || !cross) return;
  let downX: number | null = null;
  let downT = 0;

  hit.addEventListener("pointerdown", (e) => {
    downX = e.clientX;
    downT = tAt(e.clientX);
    (hit as unknown as Element).setPointerCapture(e.pointerId);
  });
  hit.addEventListener("pointermove", (e) => {
    const t = tAt(e.clientX);
    cross.setAttribute("x1", String(xAt(t)));
    cross.setAttribute("x2", String(xAt(t)));
    cross.setAttribute("visibility", "visible");
    showTip(e.clientX, e.clientY, t);
    if (downX !== null && Math.abs(e.clientX - downX) > 4) {
      const a = Math.min(downT, t);
      const b = Math.max(downT, t);
      drag.setAttribute("x", String(xAt(a)));
      drag.setAttribute("width", String(Math.max(1, xAt(b) - xAt(a))));
      drag.setAttribute("visibility", "visible");
    }
  });
  hit.addEventListener("pointerleave", () => {
    cross.setAttribute("visibility", "hidden");
    el<HTMLDivElement>("chart-tip").hidden = true;
  });
  hit.addEventListener("pointerup", (e) => {
    if (downX === null) return;
    const t = tAt(e.clientX);
    if (Math.abs(e.clientX - downX) > 4) {
      setSelection([Math.min(downT, t), Math.max(downT, t)], "직접 선택한 구간");
    } else {
      const win = (currentGroup()?.windows ?? []).find(([a, b]) => t >= a && t <= b);
      if (win) setSelection([win[0], win[1]], `5시간 세션 (${fmtTime(win[0])} 시작)`);
      else setSelection(null, "");
    }
    downX = null;
    drag.setAttribute("visibility", "hidden");
  });
}

function showTip(clientX: number, clientY: number, t: number): void {
  const d = state.data;
  const g = currentGroup();
  const tip = el<HTMLDivElement>("chart-tip");
  if (!d) return;
  let nearest: Sample | undefined;
  let best = 20 * 60 * 1000;
  for (const s of g?.samples ?? []) {
    const dist = Math.abs(s[0] - t);
    if (dist < best) {
      best = dist;
      nearest = s;
    }
  }
  const bin = t - (t % d.bin_ms);
  const drop = g?.drops.find((r) => r[0] === bin);
  const byHost = activityByHost(d).get(bin);
  const win = (g?.windows ?? []).find(([a, b]) => t >= a && t <= b);
  const lines = [`<strong>${fmtDateTime(t)}</strong>`];
  if (nearest) {
    lines.push(`5시간 ${nearest[3] ? "비활성" : fmtPct(nearest[1])} · 주간 ${fmtPct(nearest[2])} <span class="muted">(${fmtTime(nearest[0])} 기록)</span>`);
  }
  if (drop) lines.push(`10분 소모: 5시간 ${(drop[1] * 100).toFixed(1)}%p · 주간 ${(drop[2] * 100).toFixed(2)}%p`);
  if (byHost) {
    for (const [h, [uc, ac]] of [...byHost.entries()].sort()) {
      lines.push(`<span style="color:${hostColor(h)}">■</span> ${esc(h)}: 입력 ${fmtChars(uc)} · 출력 ${fmtChars(ac)}`);
    }
  }
  lines.push(win ? `<span class="tip-red">5시간 세션 ${fmtTime(win[0])}~${fmtTime(win[1])}</span> (클릭하면 선택)` : `<span class="muted">드래그해서 구간 선택</span>`);
  tip.innerHTML = lines.join("<br />");
  tip.hidden = false;
  const card = el<HTMLElement>("chart-card").getBoundingClientRect();
  let left = clientX - card.left + 14;
  if (left + 280 > card.width) left = clientX - card.left - 294;
  tip.style.left = `${Math.max(4, left)}px`;
  tip.style.top = `${Math.max(4, clientY - card.top + 10)}px`;
}

function setSelection(sel: [number, number] | null, label: string): void {
  state.sel = sel;
  state.selLabel = label;
  renderChart();
  renderList();
  renderDetail();
}

// ---------------------------------------------------------------------------
// sessions list
// ---------------------------------------------------------------------------

function aggregate(s: Session, a: number, b: number, binMs: number): Agg {
  const agg: Agg = { s, uc: 0, ac: 0, ut: 0, at: 0, first: Infinity, last: -Infinity, models: new Map(), calls: 0 };
  for (const [bin, uc, ac, ut, at] of s.bins) {
    if (bin + binMs <= a || bin > b) continue;
    agg.uc += uc;
    agg.ac += ac;
    agg.ut += ut;
    agg.at += at;
    agg.first = Math.min(agg.first, bin);
    agg.last = Math.max(agg.last, bin + binMs);
  }
  for (const [t, mi] of s.gens) {
    if (t < a || t > b) continue;
    agg.models.set(mi, (agg.models.get(mi) || 0) + 1);
    agg.calls += 1;
    agg.first = Math.min(agg.first, t);
    agg.last = Math.max(agg.last, t);
  }
  return agg;
}

function sessionTitle(s: Session): string {
  if (s.title) return s.title;
  if (s.parent) return s.parent_title ? `하위 에이전트 · ${s.parent_title}` : "하위 에이전트";
  return "(제목 없음)";
}

function rowHtml(agg: Agg, child: boolean): string {
  const d = state.data!;
  const s = agg.s;
  const models = [...agg.models.entries()]
    .sort((x, y) => y[1] - x[1])
    .map(([mi, n]) => `<span class="chip">${esc(modelLabel(d.models[mi] || "?"))} ×${n}</span>`)
    .join("");
  const badges = [
    hostBadge(s.host),
    s.app !== "antigravity" ? `<span class="badge">${esc(s.app)}</span>` : "",
    child || s.parent ? `<span class="badge badge-sub">하위 에이전트</span>` : "",
    s.live_status === "live_missing" ? `<span class="badge badge-missing">원본 삭제됨</span>` : "",
  ].join("");
  const span = Number.isFinite(agg.first) ? fmtRange(agg.first, agg.last) : "";
  return `
    <button type="button" class="srow ${child ? "srow-child" : ""} ${state.selectedKey === s.key ? "selected" : ""}" data-key="${esc(s.key)}">
      <div class="srow-top"><span class="srow-title">${esc(sessionTitle(s))}</span>${badges}</div>
      <div class="srow-models">${models || `<span class="muted">모델 호출 기록 없음</span>`}</div>
      <div class="srow-stats">
        <span>입력 <strong>${fmtChars(agg.uc)}</strong></span>
        <span>출력 <strong>${fmtChars(agg.ac)}</strong></span>
        <span class="muted">턴 ${agg.ut}/${agg.at} · 호출 ${agg.calls}회</span>
        <span class="muted">${esc(span)}</span>
      </div>
    </button>`;
}

function renderList(): void {
  const d = state.data;
  const list = el<HTMLDivElement>("session-list");
  const [a, b] = viewRange();
  el<HTMLSpanElement>("sel-label").textContent = state.sel
    ? `${state.selLabel}: ${fmtRange(a, b)}`
    : d
      ? `표시 구간 전체: ${fmtRange(a, b)}`
      : "";
  el<HTMLButtonElement>("sel-clear").hidden = !state.sel;
  if (!d) {
    list.innerHTML = "";
    el<HTMLDivElement>("totals").innerHTML = "";
    return;
  }
  const aggs = d.sessions.map((s) => aggregate(s, a, b, d.bin_ms)).filter((x) => x.ut + x.at + x.calls > 0);
  const byKey = new Map(aggs.map((x) => [`${x.s.host}/${x.s.app}/${x.s.cid}`, x]));
  const children = new Map<string, Agg[]>();
  const top: Agg[] = [];
  for (const x of aggs) {
    const parentKey = `${x.s.host}/${x.s.app}/${x.s.parent}`;
    if (x.s.parent && byKey.has(parentKey)) {
      const arr = children.get(parentKey) || [];
      arr.push(x);
      children.set(parentKey, arr);
    } else {
      top.push(x);
    }
  }
  top.sort((x, y) => y.last - x.last);
  const tot = aggs.reduce((acc, x) => ({ uc: acc.uc + x.uc, ac: acc.ac + x.ac, calls: acc.calls + x.calls }), { uc: 0, ac: 0, calls: 0 });
  const perHost = new Map<string, number>();
  for (const x of top) perHost.set(x.s.host, (perHost.get(x.s.host) || 0) + 1);
  const hostNote =
    perHost.size > 1
      ? ` · ${[...perHost.entries()].sort().map(([h, n]) => `<span style="color:${hostColor(h)}">${esc(h)}</span> ${n}개`).join(", ")}`
      : "";
  el<HTMLDivElement>("totals").innerHTML = aggs.length
    ? `대화 <strong>${top.length}</strong>개${aggs.length > top.length ? ` (하위 에이전트 ${aggs.length - top.length}개)` : ""} · 입력 <strong>${fmtChars(tot.uc)}</strong> · 출력 <strong>${fmtChars(tot.ac)}</strong> · 모델 호출 <strong>${tot.calls}</strong>회${hostNote}`
    : "";
  if (aggs.length === 0) {
    list.innerHTML = `<div class="empty-state">이 구간에 기록된 Antigravity 대화가 없습니다.</div>`;
    return;
  }
  const html: string[] = [];
  for (const x of top) {
    html.push(rowHtml(x, false));
    const key = `${x.s.host}/${x.s.app}/${x.s.cid}`;
    for (const c of (children.get(key) || []).sort((p, q) => p.first - q.first)) html.push(rowHtml(c, true));
  }
  list.innerHTML = html.join("");
  list.querySelectorAll<HTMLButtonElement>(".srow").forEach((btn) =>
    btn.addEventListener("click", () => {
      state.selectedKey = btn.dataset.key || "";
      renderList();
      void loadTurns();
    }),
  );
}

// ---------------------------------------------------------------------------
// turns detail
// ---------------------------------------------------------------------------

function turnsKey(): string {
  const [a, b] = viewRange();
  return `${state.selectedKey}@${a}-${b}`;
}

async function loadTurns(): Promise<void> {
  const d = state.data;
  if (!d || !state.selectedKey) return renderDetail();
  const key = turnsKey();
  if (state.turns.has(key)) return renderDetail();
  const s = d.sessions.find((x) => x.key === state.selectedKey);
  if (!s) return renderDetail();
  const [a, b] = viewRange();
  state.turnsLoading = true;
  state.turnsError = "";
  renderDetail();
  try {
    const res = await src.fetchTurns(s, Math.floor(a), Math.ceil(b));
    if (res.error) state.turnsError = res.error;
    else state.turns.set(key, res);
  } catch (err) {
    state.turnsError = `대화 조회 오류: ${String(err)}`;
  } finally {
    state.turnsLoading = false;
    renderDetail();
  }
}

function renderDetail(): void {
  const body = el<HTMLDivElement>("turns");
  if (!state.selectedKey) {
    body.innerHTML = `<div class="empty-state">위 그래프에서 구간을 고르고(빨간 5시간 세션 클릭 또는 드래그),<br />왼쪽 대화를 누르면 그 시간대에 오간 요청과 응답을 볼 수 있습니다.</div>`;
    return;
  }
  if (state.turnsLoading) {
    body.innerHTML = `<div class="empty-state">대화 내용을 불러오는 중...</div>`;
    return;
  }
  if (state.turnsError) {
    body.innerHTML = `<div class="empty-state error-text">${esc(state.turnsError)}</div>`;
    return;
  }
  const p = state.turns.get(turnsKey());
  if (!p) {
    void loadTurns();
    return;
  }
  const s = state.data?.sessions.find((x) => x.key === state.selectedKey);
  const blocks = p.turns
    .map((t) => {
      const user = t.role === "user";
      return `
        <article class="msg ${user ? "msg-user" : "msg-assistant"}">
          <div class="msg-head">
            <span class="role ${user ? "role-user" : "role-assistant"}">${user ? "User" : "Agent"}</span>
            ${t.model ? `<span class="chip">${esc(t.model)}</span>` : ""}
            <span class="muted">${t.ts ? fmtDateTime(t.ts) : ""} · ${fmtChars(t.chars)}</span>
          </div>
          <div class="msg-body">${formatMessageHtml(t.content)}</div>
        </article>`;
    })
    .join("");
  body.innerHTML = `
    <div class="detail-head">
      <div class="detail-title">${esc(s ? sessionTitle(s) : p.title || p.cid)} ${s ? hostBadge(s.host) : ""}</div>
      <div class="muted">${esc(p.workspace || "")}</div>
      <div class="muted">${p.start && p.end ? fmtRange(p.start, p.end) : ""} · ${p.turns.length}개 메시지${p.omitted ? ` (용량 제한으로 ${p.omitted}개 생략)` : ""}</div>
    </div>
    ${blocks || `<div class="empty-state">이 구간에 텍스트로 오간 메시지가 없습니다 (도구 실행만 있었던 구간일 수 있습니다).</div>`}`;
}

// ---------------------------------------------------------------------------
// header
// ---------------------------------------------------------------------------

function renderHeader(): void {
  const d = state.data;
  el<HTMLDivElement>("group-pills").innerHTML = (d?.groups ?? [])
    .map((g) => `<button type="button" class="pill-btn ${g.name === currentGroup()?.name ? "active" : ""}" data-group="${esc(g.name)}">${esc(g.name || "기타")}</button>`)
    .join("");
  el<HTMLDivElement>("group-pills")
    .querySelectorAll<HTMLButtonElement>(".pill-btn")
    .forEach((btn) =>
      btn.addEventListener("click", () => {
        state.group = btn.dataset.group || "";
        if (state.sel && state.selLabel.startsWith("5시간")) state.sel = null;
        renderAll();
      }),
    );
  if (src.mode === "live") {
    const rangePills = el<HTMLDivElement>("range-pills");
    rangePills.innerHTML = RANGES.map(
      (r) => `<button type="button" class="pill-btn ${r.hours === state.hours ? "active" : ""}" data-hours="${r.hours}">${r.label}</button>`,
    ).join("");
    rangePills.querySelectorAll<HTMLButtonElement>(".pill-btn").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.hours = Number(btn.dataset.hours || 24);
        state.sel = null;
        void load(false);
      }),
    );
  }
  const g = currentGroup();
  const last = g?.samples.filter((s) => !d || s[0] <= d.end).slice(-1)[0];
  const status = last
    ? `${src.mode === "live" ? "현재" : "마지막"} 5시간 ${last[3] ? "비활성" : fmtPct(last[1])} · 주간 ${fmtPct(last[2])} (${fmtDateTime(last[0])} 기록)`
    : "할당량 기록 없음";
  let text = "";
  if (d && src.mode === "live") {
    text = `${status} · 갱신 ${fmtTime(d.generated_at)}${d.quota_hosts.length ? ` · 할당량 기록 PC: ${d.quota_hosts.join(", ")}` : ""}`;
  } else if (d) {
    const hosts = hostsOf(d);
    text = `오프라인 보기 · 데스크탑 ${hosts.length}개 · ${fmtRange(d.start, d.end)} · ${status}`;
  } else if (state.loading) {
    text = "불러오는 중...";
  }
  el<HTMLSpanElement>("updated").textContent = text;
}

function renderAll(): void {
  renderHeader();
  renderChart();
  renderList();
  renderDetail();
}

export function applyData(d: Dashboard): void {
  state.data = d;
  if (src.mode === "live") state.hours = d.hours || state.hours;
  if (!d.groups.some((g) => g.name === state.group)) state.group = d.groups[0]?.name ?? "";
  state.hostColors.clear();
  hostsOf(d).forEach((h, i) => state.hostColors.set(h, HOST_COLORS[i % HOST_COLORS.length]));
  state.turns.clear();
  if (state.selectedKey && !d.sessions.some((s) => s.key === state.selectedKey)) state.selectedKey = "";
  if (state.sel && (state.sel[1] < d.start || state.sel[0] > d.end)) state.sel = null;
  renderAll();
}

export function hasData(): boolean {
  return state.data !== null;
}

export async function load(refresh: boolean): Promise<void> {
  if (!src.fetchDashboard) return;
  state.loading = true;
  renderHeader();
  try {
    const d = await src.fetchDashboard(state.hours, refresh);
    if (d) applyData(d);
  } catch (err) {
    toast(`불러오기 실패: ${String(err)}`, true);
  } finally {
    state.loading = false;
    renderHeader();
  }
}

// ---------------------------------------------------------------------------
// export dialog (live mode)
// ---------------------------------------------------------------------------

function openExport(): void {
  const d = state.data;
  const [a, b] = state.sel ?? (d ? [d.start, d.end] : [Date.now() - 86_400_000, Date.now()]);
  el<HTMLInputElement>("exp-start").value = toLocalInput(a);
  el<HTMLInputElement>("exp-end").value = toLocalInput(Math.min(b, Date.now()));
  el<HTMLDivElement>("exp-result").innerHTML = "";
  el<HTMLDivElement>("export-modal").hidden = false;
}

function setExportRange(kind: string): void {
  const d = state.data;
  const now = Date.now();
  let range: [number, number] | null = null;
  if (kind === "sel") range = state.sel;
  else if (kind === "view" && d) range = [d.start, d.end];
  else if (kind === "today") {
    const t = new Date();
    t.setHours(0, 0, 0, 0);
    range = [t.getTime(), now];
  } else if (Number(kind) > 0) range = [now - Number(kind) * 3_600_000, now];
  if (!range) {
    toast("선택한 구간이 없습니다. 그래프에서 먼저 구간을 고르세요.", true);
    return;
  }
  el<HTMLInputElement>("exp-start").value = toLocalInput(range[0]);
  el<HTMLInputElement>("exp-end").value = toLocalInput(Math.min(range[1], now));
}

async function runExport(): Promise<void> {
  if (!src.exportZip) return;
  const a = new Date(el<HTMLInputElement>("exp-start").value).getTime();
  const b = new Date(el<HTMLInputElement>("exp-end").value).getTime();
  const out = el<HTMLDivElement>("exp-result");
  if (!Number.isFinite(a) || !Number.isFinite(b) || b <= a) {
    out.innerHTML = `<span class="error-text">시작과 종료 날짜·시간을 확인하세요 (종료가 시작보다 늦어야 합니다).</span>`;
    return;
  }
  const btn = el<HTMLButtonElement>("exp-run");
  btn.disabled = true;
  out.innerHTML = `<span class="muted">ZIP을 만드는 중... (대화 원문까지 담기 때문에 몇 초 걸릴 수 있습니다)</span>`;
  try {
    const r = await src.exportZip(a, b);
    if (r.error) {
      out.innerHTML = `<span class="error-text">${esc(r.error)}</span>`;
      return;
    }
    out.innerHTML = `
      <div><strong>저장됨</strong> · ${fmtBytes(r.bytes)} · 대화 ${r.sessions}개 · 메시지 ${r.turns}개</div>
      <code class="exp-path">${esc(r.path)}</code>
      <div class="exp-actions">
        ${r.download_url ? `<a class="btn-primary" href="${esc(r.download_url)}" download="${esc(r.filename)}">다운로드</a>` : ""}
        ${src.reveal ? `<button type="button" id="exp-reveal" class="btn-secondary">폴더 열기</button>` : ""}
        <button type="button" id="exp-copy" class="btn-secondary">경로 복사</button>
      </div>`;
    document.getElementById("exp-copy")?.addEventListener("click", () => {
      void copyText(r.path).then(() => toast("경로를 복사했습니다."));
    });
    document.getElementById("exp-reveal")?.addEventListener("click", () => {
      void src.reveal?.(r.path).then((ok) => (ok ? null : toast("폴더를 열지 못했습니다.", true)));
    });
    toast(`내보내기 완료: ${r.filename}`);
  } catch (err) {
    out.innerHTML = `<span class="error-text">내보내기 실패: ${esc(String(err))}</span>`;
  } finally {
    btn.disabled = false;
  }
}

// ---------------------------------------------------------------------------
// mount
// ---------------------------------------------------------------------------

export function mount(source: DataSource): void {
  src = source;
  document.body.classList.add(`mode-${source.mode}`);
  el<HTMLButtonElement>("sel-clear").addEventListener("click", () => setSelection(null, ""));
  new ResizeObserver(() => renderChart()).observe(el<HTMLDivElement>("chart"));

  const refresh = document.getElementById("refresh");
  const exportBtn = document.getElementById("export-btn");
  if (source.mode === "live") {
    refresh?.addEventListener("click", () => void load(true));
    if (source.exportZip && exportBtn) {
      exportBtn.addEventListener("click", openExport);
      el<HTMLButtonElement>("exp-close").addEventListener("click", () => (el<HTMLDivElement>("export-modal").hidden = true));
      el<HTMLButtonElement>("exp-run").addEventListener("click", () => void runExport());
      document.querySelectorAll<HTMLButtonElement>("[data-quick]").forEach((b) =>
        b.addEventListener("click", () => setExportRange(b.dataset.quick || "")),
      );
    } else {
      exportBtn?.remove();
    }
  } else {
    refresh?.remove();
    exportBtn?.remove();
    document.getElementById("range-pills")?.remove();
  }
  renderAll();
}
