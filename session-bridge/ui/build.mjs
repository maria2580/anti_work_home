import { build } from "esbuild";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const distDir = resolve(here, "dist");
mkdirSync(distDir, { recursive: true });

const result = await build({
  entryPoints: [resolve(here, "app.ts")],
  bundle: true,
  write: false,
  format: "iife",
  platform: "browser",
  target: ["es2022"],
  minify: true,
});

const bundledJs = result.outputFiles[0].text.replace(/<\/script>/gi, "<\\/script>");

const css = `
  *, *::before, *::after { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    height: 100%;
    background: var(--color-background-primary, #ffffff);
    color: var(--color-text-primary, #1f2328);
    font-family: var(--font-sans, system-ui, -apple-system, sans-serif);
    font-size: 13px;
    line-height: 1.5;
  }
  [data-theme="dark"] body {
    background: var(--color-background-primary, #14161a);
    color: var(--color-text-primary, #e6edf3);
  }
  code, pre {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }
  .shell {
    display: flex;
    height: 100vh;
    min-height: 460px;
    width: 100%;
    overflow: hidden;
  }
  .master-pane {
    width: 340px;
    max-width: 100%;
    flex-shrink: 0;
    display: flex;
    flex-direction: column;
    border-right: 1px solid var(--color-border-primary, #d0d7de);
    background: var(--color-background-secondary, #f6f8fa);
    min-height: 0;
  }
  .detail-pane {
    flex: 1;
    min-width: 0;
    min-height: 0;
    display: flex;
    flex-direction: column;
    background: var(--color-background-primary, #ffffff);
  }
  .is-hidden { display: none !important; }
  .master-header {
    padding: 12px;
    border-bottom: 1px solid var(--color-border-primary, #d0d7de);
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .title-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .title-bar h1 {
    margin: 0;
    font-size: 15px;
    font-weight: 600;
  }
  .title-actions {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .count-pill {
    font-size: 12px;
    padding: 2px 8px;
    border-radius: 999px;
    background: var(--color-background-tertiary, #eaeef2);
    border: 1px solid var(--color-border-primary, #d0d7de);
    color: var(--color-text-secondary, #59636e);
  }
  .input-box, .select-box {
    width: 100%;
    font-size: 12px;
    padding: 6px 10px;
    border-radius: 6px;
    border: 1px solid var(--color-border-primary, #d0d7de);
    background: var(--color-background-primary, #ffffff);
    color: var(--color-text-primary, #1f2328);
    outline: none;
  }
  .input-box:focus, .select-box:focus {
    border-color: var(--color-ring-primary, #0969da);
  }
  .filter-pills {
    display: flex;
    gap: 6px;
    overflow-x: auto;
    white-space: nowrap;
  }
  .pill-btn {
    font-size: 12px;
    padding: 4px 10px;
    border-radius: 6px;
    border: 1px solid var(--color-border-primary, #d0d7de);
    background: var(--color-background-primary, #ffffff);
    color: var(--color-text-primary, #1f2328);
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 5px;
  }
  .pill-btn.active {
    background: var(--color-ring-primary, #0969da);
    color: #ffffff;
    border-color: var(--color-ring-primary, #0969da);
  }
  .session-list {
    flex: 1;
    overflow-y: auto;
    min-height: 0;
  }
  .session-card {
    width: 100%;
    text-align: left;
    padding: 11px 12px;
    border: none;
    border-bottom: 1px solid var(--color-border-primary, #d0d7de);
    border-left: 3px solid transparent;
    background: transparent;
    color: inherit;
    cursor: pointer;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .session-card:hover {
    background: var(--color-background-tertiary, #eaeef2);
  }
  .session-card.selected {
    background: var(--color-background-primary, #ffffff);
    border-left-color: var(--color-ring-primary, #0969da);
  }
  .session-card-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
  }
  .session-card-title {
    font-size: 13px;
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .session-card-preview {
    font-size: 12px;
    color: var(--color-text-secondary, #59636e);
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .session-card-ws {
    font-size: 12px;
    color: var(--color-text-secondary, #59636e);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }
  .badge {
    font-size: 12px;
    font-weight: 600;
    padding: 1px 7px;
    border-radius: 5px;
    border: 1px solid var(--color-border-primary, #d0d7de);
  }
  .badge-claude {
    background: var(--color-background-info, #ddf4ff);
    color: var(--color-text-info, #0969da);
  }
  .badge-codex {
    background: var(--color-background-success, #dafbe1);
    color: var(--color-text-success, #1a7f37);
  }
  .meta-muted {
    font-size: 12px;
    color: var(--color-text-secondary, #59636e);
  }
  .mobile-bar {
    display: none;
    padding: 8px 12px;
    border-bottom: 1px solid var(--color-border-primary, #d0d7de);
    background: var(--color-background-secondary, #f6f8fa);
    align-items: center;
    justify-content: space-between;
  }
  .detail-body {
    flex: 1;
    overflow-y: auto;
    padding: 16px;
    min-height: 0;
  }
  .detail-header-card {
    background: var(--color-background-secondary, #f6f8fa);
    border: 1px solid var(--color-border-primary, #d0d7de);
    border-radius: 8px;
    padding: 14px;
    margin-bottom: 16px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .detail-badges {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    margin-bottom: 6px;
  }
  .detail-title {
    margin: 0;
    font-size: 16px;
    font-weight: 600;
    word-break: break-word;
  }
  .detail-meta-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 6px 12px;
    font-size: 12px;
    padding-top: 8px;
    border-top: 1px solid var(--color-border-primary, #d0d7de);
  }
  .detail-meta-grid code {
    word-break: break-all;
    color: var(--color-text-primary, #1f2328);
  }
  .meta-span-2 { grid-column: 1 / -1; }
  .meta-label { color: var(--color-text-secondary, #59636e); }
  .action-bar {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    padding-top: 4px;
  }
  .btn-primary, .btn-secondary, .btn-ghost {
    font-size: 12px;
    font-weight: 500;
    padding: 6px 12px;
    border-radius: 6px;
    cursor: pointer;
    border: 1px solid var(--color-border-primary, #d0d7de);
  }
  .btn-primary {
    background: var(--color-ring-primary, #0969da);
    color: #ffffff;
    border-color: var(--color-ring-primary, #0969da);
  }
  .btn-secondary {
    background: var(--color-background-primary, #ffffff);
    color: var(--color-text-primary, #1f2328);
  }
  .btn-ghost {
    padding: 3px 8px;
    background: var(--color-background-primary, #ffffff);
    color: var(--color-text-secondary, #59636e);
  }
  button:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }
  .load-older-bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 10px 12px;
    margin-bottom: 10px;
    border-radius: 8px;
    border: 1px dashed var(--color-border-primary, #d0d7de);
    background: var(--color-background-secondary, #f6f8fa);
  }
  .hint-banner {
    font-size: 12px;
    padding: 8px 10px;
    border-radius: 6px;
    background: var(--color-background-tertiary, #eaeef2);
    color: var(--color-text-secondary, #59636e);
  }
  .thread-toolbar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 10px;
  }
  .thread-toolbar h3 {
    margin: 0;
    font-size: 14px;
    font-weight: 600;
  }
  .toggle-label {
    font-size: 12px;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    color: var(--color-text-secondary, #59636e);
    cursor: pointer;
  }
  .msg-list {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .msg-block {
    border-radius: 8px;
    border: 1px solid var(--color-border-primary, #d0d7de);
    padding: 12px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .msg-user {
    background: var(--color-background-secondary, #f6f8fa);
  }
  .msg-assistant {
    background: var(--color-background-primary, #ffffff);
  }
  .msg-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding-bottom: 6px;
    border-bottom: 1px solid var(--color-border-primary, #d0d7de);
  }
  .msg-header-left {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .role-pill {
    font-size: 12px;
    font-weight: 600;
    padding: 1px 8px;
    border-radius: 5px;
  }
  .role-user {
    background: var(--color-ring-primary, #0969da);
    color: #ffffff;
  }
  .role-assistant {
    background: var(--color-background-tertiary, #eaeef2);
    color: var(--color-text-primary, #1f2328);
    border: 1px solid var(--color-border-primary, #d0d7de);
  }
  .msg-content {
    font-size: 13px;
    line-height: 1.55;
    word-break: break-word;
  }
  .inline-code {
    font-size: 12px;
    padding: 1px 5px;
    border-radius: 4px;
    background: var(--color-background-tertiary, #eaeef2);
    border: 1px solid var(--color-border-primary, #d0d7de);
  }
  .code-block {
    margin: 8px 0;
    padding: 10px;
    border-radius: 6px;
    background: var(--color-background-tertiary, #eaeef2);
    border: 1px solid var(--color-border-primary, #d0d7de);
    overflow-x: auto;
    font-size: 12px;
    line-height: 1.45;
  }
  .code-lang {
    font-size: 12px;
    color: var(--color-text-secondary, #59636e);
    margin-bottom: 4px;
  }
  .empty-state, .empty-detail {
    padding: 28px 16px;
    text-align: center;
    font-size: 12px;
    color: var(--color-text-secondary, #59636e);
  }
  .error-text {
    color: var(--color-text-danger, #cf222e);
  }
  .toast {
    position: fixed;
    right: 16px;
    bottom: 16px;
    z-index: 99;
    padding: 8px 14px;
    border-radius: 6px;
    font-size: 12px;
    font-weight: 500;
    background: var(--color-background-inverse, #24292f);
    color: var(--color-text-inverse, #ffffff);
    box-shadow: 0 4px 12px rgba(0,0,0,0.18);
  }
  .toast-error {
    background: var(--color-background-danger, #cf222e);
    color: #ffffff;
  }
  @media (max-width: 719px) {
    .master-pane {
      width: 100%;
      border-right: none;
    }
    .mobile-bar {
      display: flex;
    }
  }
`;

const html = `<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>AI Sessions</title>
  <style>${css}</style>
</head>
<body>
  <div class="shell">
    <aside id="master-pane" class="master-pane">
      <div class="master-header">
        <div class="title-bar">
          <h1>AI Sessions</h1>
          <div class="title-actions">
            <span id="matched-badge" class="count-pill">0개</span>
            <button id="refresh-btn" type="button" class="btn-ghost">새로고침</button>
          </div>
        </div>
        <input id="search-input" class="input-box" type="search" placeholder="제목, 내용, 작업 폴더, ID 검색..." />
        <div class="filter-pills">
          <button type="button" class="pill-btn active" data-source="all">전체 <span id="count-all">0</span></button>
          <button type="button" class="pill-btn" data-source="claude">Claude <span id="count-claude">0</span></button>
          <button type="button" class="pill-btn" data-source="codex">Codex <span id="count-codex">0</span></button>
        </div>
        <select id="workspace-select" class="select-box">
          <option value="">모든 작업 폴더</option>
        </select>
      </div>
      <div id="session-list" class="session-list"></div>
    </aside>

    <main id="detail-pane" class="detail-pane">
      <div class="mobile-bar">
        <button id="mobile-back-btn" type="button" class="btn-secondary">← 목록으로</button>
        <span class="meta-muted">세션 상세</span>
      </div>
      <div id="detail-body" class="detail-body"></div>
    </main>
  </div>

  <div id="toast" class="toast" hidden></div>

  <script>${bundledJs}</script>
</body>
</html>
`;

writeFileSync(resolve(distDir, "app.html"), html, "utf-8");
console.log("Built ui/dist/app.html (" + Buffer.byteLength(html, "utf-8") + " bytes)");

// ---------------------------------------------------------------------------
// Quota Timeline (quota.ts -> dist/quota.html)
// ---------------------------------------------------------------------------

async function bundle(entry) {
  const r = await build({
    entryPoints: [resolve(here, entry)],
    bundle: true,
    write: false,
    format: "iife",
    platform: "browser",
    target: ["es2022"],
    minify: true,
  });
  return r.outputFiles[0].text.replace(/<\/script>/gi, "<\\/script>");
}
const quotaJs = await bundle("quota.ts");
const viewerJs = await bundle("viewer.ts");

const quotaCss = `
  *, *::before, *::after { box-sizing: border-box; }
  html, body {
    margin: 0; padding: 0; height: 100%;
    background: var(--color-background-primary, #ffffff);
    color: var(--color-text-primary, #1f2328);
    font-family: var(--font-sans, system-ui, -apple-system, sans-serif);
    font-size: 13px; line-height: 1.5;
  }
  code, pre { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
  .q-shell { display: flex; flex-direction: column; height: 100vh; min-height: 860px; }
  .q-header {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px;
    padding: 10px 14px; border-bottom: 1px solid var(--color-border-primary, #d0d7de);
  }
  .q-title { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; min-width: 0; }
  .q-title h1 { margin: 0; font-size: 15px; font-weight: 600; }
  .q-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .filter-pills { display: flex; gap: 4px; flex-wrap: wrap; }
  .pill-btn {
    font-size: 12px; padding: 3px 9px; border-radius: 6px; cursor: pointer;
    border: 1px solid var(--color-border-primary, #d0d7de);
    background: var(--color-background-primary, #ffffff); color: var(--color-text-primary, #1f2328);
  }
  .pill-btn.active { background: var(--color-ring-primary, #0969da); border-color: var(--color-ring-primary, #0969da); color: #ffffff; }
  .btn-ghost {
    font-size: 12px; padding: 3px 9px; border-radius: 6px; cursor: pointer;
    border: 1px solid var(--color-border-primary, #d0d7de);
    background: var(--color-background-primary, #ffffff); color: var(--color-text-secondary, #59636e);
  }
  .muted { color: var(--color-text-secondary, #59636e); font-size: 12px; }
  .q-chart-card { position: relative; padding: 6px 10px 0; border-bottom: 1px solid var(--color-border-primary, #d0d7de); }
  .q-legend { display: flex; flex-wrap: wrap; gap: 14px; font-size: 12px; color: var(--color-text-secondary, #59636e); padding: 2px 4px 0; }
  .lg { display: inline-flex; align-items: center; gap: 5px; }
  .lg i { display: inline-block; width: 16px; height: 0; border-top: 2px solid; }
  .lg-5h i { border-color: #dc2626; }
  .lg-wk i { border-color: #2563eb; border-top-style: dashed; }
  .lg-band i { height: 10px; border: none; background: rgba(220, 38, 38, 0.16); }
  .lg-sel i { height: 10px; border: 1px solid #0969da; background: rgba(9, 105, 218, 0.10); }
  .q-chart { width: 100%; min-height: 480px; user-select: none; }
  .q-chart svg { display: block; }
  .q-chart .band { fill: rgba(220, 38, 38, 0.13); }
  .q-chart .band-start { stroke: #dc2626; stroke-width: 1; stroke-dasharray: 3 3; }
  .q-chart .band-label { fill: #dc2626; font-size: 11px; font-weight: 600; }
  .q-chart .grid { stroke: var(--color-border-primary, #d0d7de); stroke-width: 1; opacity: 0.7; }
  .q-chart .tick { stroke: var(--color-text-secondary, #59636e); }
  .q-chart .axis { fill: var(--color-text-secondary, #59636e); font-size: 11px; }
  .q-chart .lane-frame { fill: var(--color-background-secondary, #f6f8fa); stroke: var(--color-border-primary, #d0d7de); stroke-width: 1; }
  .q-chart .lane-title { fill: var(--color-text-primary, #1f2328); font-size: 12px; font-weight: 600; }
  .q-chart .lane-sub { fill: var(--color-text-secondary, #59636e); font-weight: 400; font-size: 11px; }
  .q-chart .line-5h { fill: none; stroke: #dc2626; stroke-width: 2; }
  .q-chart .dot-5h { fill: #dc2626; }
  .q-chart .line-weekly { fill: none; stroke: #2563eb; stroke-width: 1.6; stroke-dasharray: 5 4; }
  .q-chart .bar-5h { fill: #dc2626; opacity: 0.75; }
  .q-chart .bar-weekly { fill: #2563eb; opacity: 0.85; }
  .q-chart .bar-agent { fill: #57606a; opacity: 0.75; }
  .q-chart .bar-user { fill: var(--color-ring-primary, #0969da); opacity: 0.7; }
  .q-chart .now { stroke: var(--color-text-secondary, #59636e); stroke-dasharray: 2 3; }
  .q-chart .sel { fill: rgba(9, 105, 218, 0.10); stroke: #0969da; stroke-width: 1.2; }
  .q-chart .sel-drag { stroke-dasharray: 4 3; }
  .q-chart .cross { stroke: var(--color-text-primary, #1f2328); stroke-width: 1; opacity: 0.35; pointer-events: none; }
  .q-chart .hit { fill: transparent; cursor: crosshair; }
  .q-tip {
    position: absolute; z-index: 5; pointer-events: none; max-width: 270px;
    padding: 7px 9px; border-radius: 6px; font-size: 12px; line-height: 1.45;
    background: var(--color-background-primary, #ffffff); color: var(--color-text-primary, #1f2328);
    border: 1px solid var(--color-border-primary, #d0d7de); box-shadow: 0 4px 14px rgba(0,0,0,0.14);
  }
  .tip-red { color: #dc2626; font-weight: 600; }
  .q-bottom { flex: 1; min-height: 0; display: flex; flex-direction: column; }
  .q-selbar {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px;
    padding: 7px 14px; background: var(--color-background-secondary, #f6f8fa);
    border-bottom: 1px solid var(--color-border-primary, #d0d7de);
  }
  .q-selbar-left { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
  #sel-label { font-weight: 600; }
  .q-split { flex: 1; min-height: 0; display: grid; grid-template-columns: minmax(300px, 40%) 1fr; }
  .q-list { overflow-y: auto; min-height: 0; border-right: 1px solid var(--color-border-primary, #d0d7de); }
  .q-detail { overflow-y: auto; min-height: 0; padding: 12px 14px; }
  .srow {
    width: 100%; text-align: left; display: flex; flex-direction: column; gap: 4px;
    padding: 9px 12px; border: none; border-bottom: 1px solid var(--color-border-primary, #d0d7de);
    border-left: 3px solid transparent; background: transparent; color: inherit; cursor: pointer;
  }
  .srow:hover { background: var(--color-background-tertiary, #eaeef2); }
  .srow.selected { border-left-color: var(--color-ring-primary, #0969da); background: var(--color-background-secondary, #f6f8fa); }
  .srow-child { padding-left: 28px; }
  .srow-top { display: flex; align-items: center; gap: 6px; min-width: 0; }
  .srow-title { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .srow-models { display: flex; flex-wrap: wrap; gap: 4px; }
  .srow-stats { display: flex; flex-wrap: wrap; gap: 4px 12px; font-size: 12px; }
  .chip {
    font-size: 11px; padding: 0 7px; border-radius: 999px; white-space: nowrap;
    background: var(--color-background-tertiary, #eaeef2); border: 1px solid var(--color-border-primary, #d0d7de);
  }
  .badge {
    font-size: 11px; font-weight: 600; padding: 0 6px; border-radius: 5px; white-space: nowrap;
    border: 1px solid var(--color-border-primary, #d0d7de); color: var(--color-text-secondary, #59636e);
  }
  .badge-sub { background: var(--color-background-info, #ddf4ff); color: var(--color-text-info, #0969da); }
  .badge-missing { background: var(--color-background-danger, #ffebe9); color: var(--color-text-danger, #cf222e); }
  .detail-head { margin-bottom: 10px; padding-bottom: 8px; border-bottom: 1px solid var(--color-border-primary, #d0d7de); }
  .detail-title { font-size: 15px; font-weight: 600; word-break: break-word; }
  .msg { border: 1px solid var(--color-border-primary, #d0d7de); border-radius: 8px; padding: 10px 12px; margin-bottom: 8px; }
  .msg-user { background: var(--color-background-secondary, #f6f8fa); }
  .msg-head { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 6px; }
  .role { font-size: 12px; font-weight: 600; padding: 0 8px; border-radius: 5px; }
  .role-user { background: var(--color-ring-primary, #0969da); color: #ffffff; }
  .role-assistant { border: 1px solid var(--color-border-primary, #d0d7de); background: var(--color-background-tertiary, #eaeef2); }
  .msg-body { word-break: break-word; }
  .inline-code {
    font-size: 12px; padding: 1px 5px; border-radius: 4px;
    background: var(--color-background-tertiary, #eaeef2); border: 1px solid var(--color-border-primary, #d0d7de);
  }
  .code-block {
    margin: 6px 0; padding: 8px 10px; border-radius: 6px; overflow-x: auto; font-size: 12px;
    background: var(--color-background-tertiary, #eaeef2); border: 1px solid var(--color-border-primary, #d0d7de);
  }
  .code-lang { font-size: 11px; color: var(--color-text-secondary, #59636e); }
  .empty-state { padding: 24px 14px; text-align: center; font-size: 12px; color: var(--color-text-secondary, #59636e); }
  .error-text { color: var(--color-text-danger, #cf222e); }
  .toast {
    position: fixed; right: 16px; bottom: 16px; z-index: 99; padding: 8px 14px; border-radius: 6px; font-size: 12px;
    background: var(--color-background-inverse, #24292f); color: var(--color-text-inverse, #ffffff);
  }
  .toast-error { background: var(--color-background-danger, #cf222e); color: #ffffff; }
  .btn-primary, .btn-secondary {
    font-size: 12px; font-weight: 500; padding: 5px 12px; border-radius: 6px; cursor: pointer; text-decoration: none;
    border: 1px solid var(--color-border-primary, #d0d7de); display: inline-flex; align-items: center; gap: 4px;
  }
  .btn-primary { background: var(--color-ring-primary, #0969da); border-color: var(--color-ring-primary, #0969da); color: #ffffff; }
  .btn-secondary { background: var(--color-background-primary, #ffffff); color: var(--color-text-primary, #1f2328); }
  button:disabled { opacity: 0.6; cursor: not-allowed; }
  .badge-host { background: var(--color-background-primary, #ffffff); }
  .modal, .loader {
    position: fixed; inset: 0; z-index: 50; display: flex; align-items: center; justify-content: center;
    background: rgba(15, 20, 25, 0.38); padding: 16px;
  }
  .modal[hidden], .loader[hidden] { display: none; }
  .modal-card, .loader-card {
    width: min(560px, 100%); max-height: 100%; overflow-y: auto; border-radius: 10px; padding: 18px;
    background: var(--color-background-primary, #ffffff); color: var(--color-text-primary, #1f2328);
    border: 1px solid var(--color-border-primary, #d0d7de); box-shadow: 0 12px 32px rgba(0,0,0,0.22);
  }
  .modal-card h2, .loader-card h2 { margin: 0 0 10px; font-size: 15px; }
  .exp-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  .exp-grid label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; font-weight: 600; }
  .exp-grid input {
    font-size: 13px; padding: 6px 8px; border-radius: 6px; border: 1px solid var(--color-border-primary, #d0d7de);
    background: var(--color-background-primary, #ffffff); color: var(--color-text-primary, #1f2328);
  }
  .exp-quick { display: flex; flex-wrap: wrap; gap: 6px; margin: 10px 0; }
  .exp-result { margin: 10px 0; font-size: 12px; display: flex; flex-direction: column; gap: 6px; }
  .exp-result:empty { display: none; }
  .exp-path { word-break: break-all; padding: 6px 8px; border-radius: 6px; background: var(--color-background-tertiary, #eaeef2); }
  .exp-actions, .modal-actions, .loader-actions { display: flex; flex-wrap: wrap; gap: 8px; }
  .modal-actions { justify-content: flex-end; margin-top: 12px; }
  .loader-card p { margin: 0 0 12px; }
  .loader-drop {
    border: 2px dashed var(--color-border-primary, #d0d7de); border-radius: 10px; padding: 18px; text-align: center;
    margin-bottom: 12px; color: var(--color-text-secondary, #59636e);
  }
  body.dragging .loader-drop, body.dragging .q-shell { outline: 3px dashed #0969da; outline-offset: -6px; }
  #loader-status ul { margin: 4px 0 0; padding-left: 18px; }
  #loader-status:empty { display: none; }
  @media (max-width: 760px) {
    .q-split { grid-template-columns: 1fr; grid-template-rows: minmax(180px, 45%) 1fr; }
    .q-list { border-right: none; border-bottom: 1px solid var(--color-border-primary, #d0d7de); }
  }
`;

function dashboardHtml(js, viewer) {
  const title = viewer ? "Quota Timeline Viewer" : "Quota Timeline";
  const controls = viewer
    ? `<button id="open-data" type="button" class="btn-ghost">데이터 열기/추가</button>`
    : `<div id="range-pills" class="filter-pills"></div>
        <button id="refresh" type="button" class="btn-ghost">새로고침</button>
        <button id="export-btn" type="button" class="btn-primary">내보내기</button>`;
  const exportModal = `
  <div id="export-modal" class="modal" hidden>
    <div class="modal-card">
      <h2>내보내기 (ZIP)</h2>
      <div class="exp-grid">
        <label>시작 날짜·시간<input id="exp-start" type="datetime-local" /></label>
        <label>종료 날짜·시간<input id="exp-end" type="datetime-local" /></label>
      </div>
      <div class="exp-quick">
        <button type="button" class="pill-btn" data-quick="sel">선택한 구간</button>
        <button type="button" class="pill-btn" data-quick="view">표시 중인 구간</button>
        <button type="button" class="pill-btn" data-quick="today">오늘</button>
        <button type="button" class="pill-btn" data-quick="24">최근 24시간</button>
        <button type="button" class="pill-btn" data-quick="168">최근 7일</button>
      </div>
      <div class="muted">이 구간의 할당량 기록과 Antigravity 대화(요청·응답 전문)를, 백엔드 없이 여는 뷰어 HTML과 함께 ZIP으로 만듭니다.
        ZIP 안에는 <code>Quota Timeline Viewer.html</code>과 이 PC 이름의 폴더가 들어 있고, 다운로드 폴더에 저장됩니다.</div>
      <div id="exp-result" class="exp-result"></div>
      <div class="modal-actions">
        <button id="exp-close" type="button" class="btn-secondary">닫기</button>
        <button id="exp-run" type="button" class="btn-primary">ZIP 만들기</button>
      </div>
    </div>
  </div>`;
  const loader = `
  <div id="loader" class="loader">
    <div class="loader-card">
      <h2>내보낸 데이터 불러오기</h2>
      <p>이 HTML과 같은 폴더(데스크탑 이름 폴더들이 들어 있는 폴더)를 선택하거나, 폴더·ZIP·JSON을 이 화면에 끌어다 놓으세요.
        여러 데스크탑 폴더를 한 번에 고르면 함께 합쳐서 보여줍니다.</p>
      <div class="loader-drop">여기로 끌어다 놓기</div>
      <div class="loader-actions">
        <button id="pick-folder" type="button" class="btn-primary">폴더 선택</button>
        <button id="pick-files" type="button" class="btn-secondary">파일 선택 (JSON·ZIP)</button>
        <button id="loader-clear" type="button" class="btn-secondary">모두 비우기</button>
        <button id="loader-close" type="button" class="btn-secondary">닫기</button>
      </div>
      <input id="folder-input" type="file" webkitdirectory multiple hidden />
      <input id="files-input" type="file" accept=".json,.zip" multiple hidden />
      <div id="loader-status" class="muted" style="margin-top:10px"></div>
      <p class="muted" style="margin-top:10px">브라우저 보안상 HTML이 옆 폴더를 스스로 읽을 수 없어서, 처음 한 번 폴더를 선택하는 단계가 필요합니다. 데이터는 이 PC 밖으로 전송되지 않습니다.</p>
    </div>
  </div>`;
  return `<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>${title}</title>
  <style>${quotaCss}</style>
</head>
<body>
  <div class="q-shell">
    <header class="q-header">
      <div class="q-title">
        <h1>${title}</h1>
        <span id="updated" class="muted"></span>
      </div>
      <div class="q-controls">
        <div id="group-pills" class="filter-pills"></div>
        ${controls}
      </div>
    </header>
    <section id="chart-card" class="q-chart-card">
      <div class="q-legend">
        <span class="lg lg-5h"><i></i>5시간 한도 잔량</span>
        <span class="lg lg-wk"><i></i>주간 한도 잔량</span>
        <span class="lg lg-band"><i></i>5시간 타이머 동작 중</span>
        <span class="lg lg-sel"><i></i>선택 구간</span>
      </div>
      <div id="chart" class="q-chart"></div>
      <div id="chart-tip" class="q-tip" hidden></div>
    </section>
    <section class="q-bottom">
      <div class="q-selbar">
        <div class="q-selbar-left">
          <span id="sel-label"></span>
          <span id="totals" class="muted"></span>
        </div>
        <button id="sel-clear" type="button" class="btn-ghost" hidden>선택 해제</button>
      </div>
      <div class="q-split">
        <div id="session-list" class="q-list"></div>
        <div id="turns" class="q-detail"></div>
      </div>
    </section>
  </div>
  ${viewer ? loader : exportModal}
  <div id="toast" class="toast" hidden></div>
  <script>${js}</script>
</body>
</html>
`;
}

for (const [file, js, viewer] of [
  ["quota.html", quotaJs, false],
  ["viewer.html", viewerJs, true],
]) {
  const html = dashboardHtml(js, viewer);
  writeFileSync(resolve(distDir, file), html, "utf-8");
  console.log(`Built ui/dist/${file} (` + Buffer.byteLength(html, "utf-8") + " bytes)");
}
