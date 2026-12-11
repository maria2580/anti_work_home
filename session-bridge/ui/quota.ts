// Quota Timeline inside Antigravity (MCP App). Data comes from the session-bridge MCP server;
// opened in a normal browser through `sync_cli.py --serve-dashboard` it talks to that server's /api.
import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
  type McpUiHostContext,
} from "@modelcontextprotocol/ext-apps";
import { applyData, hasData, load, mount, type Dashboard, type ExportResult, type TurnsPayload } from "./core";

const app = new App({ name: "Quota Timeline", version: "0.2.0" }, {});
const STANDALONE = window.parent === window;

function applyThemeContext(ctx?: McpUiHostContext): void {
  if (!ctx) return;
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
}

async function callTool<T>(name: string, args: Record<string, unknown>): Promise<{ data?: T; isError: boolean; text?: string }> {
  if (STANDALONE) {
    const res = await fetch(`api/${name}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(args),
    });
    const json = (await res.json()) as { structuredContent?: T; isError?: boolean };
    return { data: json.structuredContent, isError: Boolean(json.isError) };
  }
  const res = await app.callServerTool({ name, arguments: args });
  const text = (res.content || []).map((c) => ("text" in c ? String(c.text) : "")).join("\n");
  return { data: res.structuredContent as unknown as T, isError: Boolean(res.isError), text };
}

mount({
  mode: "live",
  async fetchDashboard(hours, refresh) {
    const res = await callTool<Dashboard>("app_quota_dashboard", { hours, refresh });
    if (res.isError || !res.data || res.data.error) throw new Error(res.data?.error || res.text || "데이터를 불러오지 못했습니다.");
    return res.data;
  },
  async fetchTurns(s, a, b) {
    const res = await callTool<TurnsPayload>("app_dashboard_turns", { app: s.app, cid: s.cid, start_ms: a, end_ms: b });
    if (res.isError || !res.data) {
      return { app: s.app, cid: s.cid, title: "", workspace: "", start: a, end: b, turns: [], omitted: 0, error: res.data?.error || res.text || "대화 내용을 불러오지 못했습니다." };
    }
    return res.data;
  },
  async exportZip(a, b) {
    const res = await callTool<ExportResult>("app_export_dashboard", { start_ms: a, end_ms: b });
    if (!res.data) throw new Error(res.text || "내보내기에 실패했습니다.");
    return res.data;
  },
  async reveal(path) {
    const res = await callTool<{ ok?: boolean; error?: string }>("app_reveal_export", { path });
    return Boolean(res.data?.ok) && !res.isError;
  },
});

app.ontoolresult = (result) => {
  const d = result.structuredContent as unknown as Dashboard | undefined;
  if (d && Array.isArray(d.groups)) applyData(d);
};
app.onhostcontextchanged = (ctx) => applyThemeContext(ctx);

window.setInterval(() => {
  if (!document.hidden) void load(false);
}, 10 * 60 * 1000);

async function boot(): Promise<void> {
  if (STANDALONE) {
    await load(true);
    return;
  }
  await app.connect();
  applyThemeContext(app.getHostContext());
  // opened without an initial tool result (e.g. reload): fetch it ourselves
  window.setTimeout(() => {
    if (!hasData()) void load(true);
  }, 300);
}

void boot();
