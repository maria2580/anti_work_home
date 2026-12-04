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
