// Offline Quota Timeline viewer: no backend. Reads exported data of one or more desktops
// (<HOST>/export_*.json, or the export ZIPs themselves) chosen with a folder/file picker or
// dropped on the page, merges them and shows them with the same UI as inside Antigravity.
import {
  applyData,
  computeDrops,
  computeWindows,
  el,
  esc,
  fmtRange,
  mount,
  toast,
  type Dashboard,
  type Group,
  type Sample,
  type Session,
  type Turn,
} from "./core";

const FORMAT = "session-bridge-quota-export";
const BIN_MS = 10 * 60 * 1000;

interface ExportFile {
  format: string;
  version: number;
  host: string;
  exported_at: number;
  start: number;
  end: number;
  data: Dashboard;
  turns: Record<string, Turn[]>;
}

const loaded = new Map<string, { source: string; file: ExportFile }>();
let turnsByKey = new Map<string, Turn[]>();

// ---------------------------------------------------------------------------
// merge several exports (several desktops, possibly overlapping periods)
// ---------------------------------------------------------------------------

function merge(files: ExportFile[]): Dashboard {
  const models: string[] = [];
  const modelIdx = new Map<string, number>();
  const groups = new Map<string, Map<number, Sample>>();
  const sessions = new Map<string, Session>();
  const turns = new Map<string, Map<number, Turn>>();
  const quotaHosts = new Set<string>();
  const hosts = new Set<string>();
  let start = Infinity;
  let end = -Infinity;

  for (const f of [...files].sort((a, b) => a.exported_at - b.exported_at)) {
    const d = f.data;
    start = Math.min(start, f.start);
    end = Math.max(end, f.end);
    hosts.add(f.host);
    for (const h of d.quota_hosts || []) quotaHosts.add(h);
    for (const g of d.groups || []) {
      const m = groups.get(g.name) || new Map<number, Sample>();
      for (const s of g.samples || []) m.set(s[0], s); // same account: identical timestamps are the same sample
      groups.set(g.name, m);
    }
    const remap = (d.models || []).map((k) => {
      if (!modelIdx.has(k)) {
        modelIdx.set(k, models.length);
        models.push(k);
      }
      return modelIdx.get(k)!;
    });
    for (const s of d.sessions || []) {
      const host = s.host || f.host;
      const key = `${host}/${s.app}/${s.cid}`;
      const prev = sessions.get(key);
      const bins = new Map<number, [number, number, number, number, number]>();
      for (const b of prev?.bins || []) bins.set(b[0], b);
      for (const b of s.bins || []) {
        const old = bins.get(b[0]);
        if (!old || b[1] + b[2] >= old[1] + old[2]) bins.set(b[0], b);
      }
      const gens = new Map<string, [number, number]>();
      for (const g of prev?.gens || []) gens.set(`${g[0]}|${g[1]}`, g);
      for (const g of s.gens || []) {
        const mi = remap[g[1]] ?? 0;
        gens.set(`${g[0]}|${mi}`, [g[0], mi]);
      }
      sessions.set(key, {
        ...(prev || {}),
        ...s,
        host,
        key,
        title: s.title || prev?.title || "",
        parent_title: s.parent_title || prev?.parent_title || "",
        bins: [...bins.values()].sort((a, b) => a[0] - b[0]),
        gens: [...gens.values()].sort((a, b) => a[0] - b[0]),
      });
      const tmap = turns.get(key) || new Map<number, Turn>();
      for (const t of f.turns?.[s.key] || f.turns?.[key] || []) tmap.set(t.step, t);
      turns.set(key, tmap);
    }
  }

  turnsByKey = new Map([...turns.entries()].map(([k, m]) => [k, [...m.values()].sort((a, b) => (a.ts ?? 0) - (b.ts ?? 0) || a.step - b.step)]));
  const outGroups: Group[] = [...groups.entries()]
    .map(([name, m]) => {
      const samples = [...m.values()].sort((a, b) => a[0] - b[0]);
      return { name, samples, windows: computeWindows(samples), drops: computeDrops(samples, BIN_MS) };
    })
    .sort((a, b) => (a.name.toLowerCase().includes("gemini") ? 0 : 1) - (b.name.toLowerCase().includes("gemini") ? 0 : 1) || a.name.localeCompare(b.name));

  return {
    generated_at: Date.now(),
    start: Number.isFinite(start) ? start : Date.now() - 86_400_000,
    end: Number.isFinite(end) ? end : Date.now(),
    hours: Number.isFinite(start) ? (end - start) / 3_600_000 : 24,
    hosts: [...hosts].sort(),
    bin_ms: BIN_MS,
    groups: outGroups,
    quota_hosts: [...quotaHosts].sort(),
    models,
    sessions: [...sessions.values()],
  };
}

// ---------------------------------------------------------------------------
// reading files: JSON, ZIP (stored or deflate), folders
// ---------------------------------------------------------------------------

async function inflateRaw(data: Uint8Array): Promise<Uint8Array> {
  const stream = new Blob([data]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

async function zipJsonEntries(buf: ArrayBuffer): Promise<{ name: string; text: string }[]> {
  const dv = new DataView(buf);
  const bytes = new Uint8Array(buf);
  const dec = new TextDecoder("utf-8");
  let eocd = -1;
  for (let i = buf.byteLength - 22; i >= Math.max(0, buf.byteLength - 65_557); i--) {
    if (dv.getUint32(i, true) === 0x06054b50) {
      eocd = i;
      break;
    }
  }
  if (eocd < 0) throw new Error("ZIP 형식이 아닙니다.");
  const count = dv.getUint16(eocd + 10, true);
  let p = dv.getUint32(eocd + 16, true);
  const out: { name: string; text: string }[] = [];
  for (let i = 0; i < count; i++) {
    if (dv.getUint32(p, true) !== 0x02014b50) break;
    const method = dv.getUint16(p + 10, true);
    const csize = dv.getUint32(p + 20, true);
    const nameLen = dv.getUint16(p + 28, true);
    const extraLen = dv.getUint16(p + 30, true);
    const commentLen = dv.getUint16(p + 32, true);
    const localOff = dv.getUint32(p + 42, true);
    const name = dec.decode(bytes.subarray(p + 46, p + 46 + nameLen));
    p += 46 + nameLen + extraLen + commentLen;
    if (!name.toLowerCase().endsWith(".json")) continue;
    const dataStart = localOff + 30 + dv.getUint16(localOff + 26, true) + dv.getUint16(localOff + 28, true);
    const raw = bytes.subarray(dataStart, dataStart + csize);
    const content = method === 0 ? raw : method === 8 ? await inflateRaw(raw) : null;
    if (content) out.push({ name, text: dec.decode(content) });
  }
  return out;
}

function addExport(text: string, source: string): boolean {
  let f: ExportFile;
  try {
    f = JSON.parse(text) as ExportFile;
  } catch {
    return false;
  }
  if (!f || f.format !== FORMAT || !f.data) return false;
  loaded.set(`${f.host}|${f.start}|${f.end}|${f.exported_at}`, { source, file: f });
  return true;
}

async function ingest(files: { name: string; blob: Blob }[]): Promise<void> {
  let added = 0;
  let skipped = 0;
  for (const { name, blob } of files) {
    const lower = name.toLowerCase();
    try {
      if (lower.endsWith(".json")) {
        if (addExport(await blob.text(), name)) added++;
        else skipped++;
      } else if (lower.endsWith(".zip")) {
        for (const entry of await zipJsonEntries(await blob.arrayBuffer())) {
          if (addExport(entry.text, `${name}:${entry.name}`)) added++;
        }
      }
    } catch (err) {
      skipped++;
      toast(`${name}: ${String(err)}`, true);
    }
  }
  rebuild();
  if (added) toast(`내보내기 ${added}개를 불러왔습니다.`);
  else toast(`불러올 내보내기 파일을 찾지 못했습니다${skipped ? ` (읽지 못한 파일 ${skipped}개)` : ""}.`, true);
}

function rebuild(): void {
  const items = [...loaded.values()];
  const status = el<HTMLDivElement>("loader-status");
  if (!items.length) {
    el<HTMLDivElement>("loader").hidden = false;
    status.innerHTML = "";
    return;
  }
  const byHost = new Map<string, ExportFile[]>();
  for (const { file } of items) byHost.set(file.host, [...(byHost.get(file.host) || []), file]);
  status.innerHTML =
    `<strong>불러온 데이터</strong><ul>` +
    [...byHost.entries()]
      .sort()
      .map(([h, fs]) => `<li>${esc(h)}: ${fs.map((f) => fmtRange(f.start, f.end)).join(", ")}</li>`)
      .join("") +
    `</ul>`;
  el<HTMLDivElement>("loader").hidden = true;
  applyData(merge(items.map((x) => x.file)));
}

async function entryFiles(entry: FileSystemEntry, out: { name: string; blob: Blob }[]): Promise<void> {
  if (entry.isFile) {
    const file = await new Promise<File>((res, rej) => (entry as FileSystemFileEntry).file(res, rej));
    out.push({ name: entry.fullPath || file.name, blob: file });
  } else if (entry.isDirectory) {
    const reader = (entry as FileSystemDirectoryEntry).createReader();
    for (;;) {
      const batch = await new Promise<FileSystemEntry[]>((res, rej) => reader.readEntries(res, rej));
      if (!batch.length) break;
      for (const e of batch) await entryFiles(e, out);
    }
  }
}

function fromInput(input: HTMLInputElement): void {
  const files = [...(input.files || [])].map((f) => ({ name: (f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name, blob: f as Blob }));
  input.value = "";
  void ingest(files);
}

// ---------------------------------------------------------------------------
// boot
// ---------------------------------------------------------------------------

mount({
  mode: "viewer",
  async fetchTurns(s, a, b) {
    const all = turnsByKey.get(s.key) || [];
    const turns = all.filter((t) => t.ts != null && t.ts >= a && t.ts <= b);
    return { app: s.app, cid: s.cid, host: s.host, title: s.title, workspace: s.workspace, start: a, end: b, turns, omitted: 0 };
  },
});

el<HTMLButtonElement>("pick-folder").addEventListener("click", () => el<HTMLInputElement>("folder-input").click());
el<HTMLButtonElement>("pick-files").addEventListener("click", () => el<HTMLInputElement>("files-input").click());
el<HTMLInputElement>("folder-input").addEventListener("change", (e) => fromInput(e.target as HTMLInputElement));
el<HTMLInputElement>("files-input").addEventListener("change", (e) => fromInput(e.target as HTMLInputElement));
el<HTMLButtonElement>("open-data").addEventListener("click", () => (el<HTMLDivElement>("loader").hidden = false));
el<HTMLButtonElement>("loader-close").addEventListener("click", () => {
  if (loaded.size) el<HTMLDivElement>("loader").hidden = true;
});
el<HTMLButtonElement>("loader-clear").addEventListener("click", () => {
  loaded.clear();
  turnsByKey = new Map();
  rebuild();
});

document.addEventListener("dragover", (e) => {
  e.preventDefault();
  document.body.classList.add("dragging");
});
document.addEventListener("dragleave", (e) => {
  if (e.relatedTarget === null) document.body.classList.remove("dragging");
});
document.addEventListener("drop", (e) => {
  e.preventDefault();
  document.body.classList.remove("dragging");
  const items = [...(e.dataTransfer?.items || [])];
  void (async () => {
    const out: { name: string; blob: Blob }[] = [];
    for (const it of items) {
      const entry = it.webkitGetAsEntry?.();
      if (entry) await entryFiles(entry, out);
      else {
        const f = it.getAsFile();
        if (f) out.push({ name: f.name, blob: f });
      }
    }
    await ingest(out);
  })();
});

// ?load=url1,url2 (only when served over http, e.g. by sync_cli.py --serve-dashboard)
const toLoad = new URLSearchParams(location.search).get("load");
if (toLoad && location.protocol.startsWith("http")) {
  void (async () => {
    const files: { name: string; blob: Blob }[] = [];
    for (const url of toLoad.split(",").map((u) => u.trim()).filter(Boolean)) {
      const res = await fetch(url);
      if (res.ok) files.push({ name: decodeURIComponent(url.split("/").pop() || url), blob: await res.blob() });
    }
    await ingest(files);
  })();
}
