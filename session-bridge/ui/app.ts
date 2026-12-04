import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
  type McpUiHostContext,
} from "@modelcontextprotocol/ext-apps";

interface SessionSummary {
  session_id: string;
  source: "claude" | "codex";
  source_label: string;
  title: string;
  workspace: string;
  created_at: string;
  updated_at: string;
  turn_count: number;
  preview: string;
  source_file: string;
}

interface SessionMessage {
  role: "user" | "assistant";
  timestamp: string;
  content: string;
  phase?: string;
  turn_index?: number;
}

interface SessionDetail extends SessionSummary {
  messages: SessionMessage[];
  summary_handoff_prompt: string;
  total_messages?: number;
  loaded_start?: number;
  loaded_end?: number;
  has_older?: boolean;
  older_count?: number;
}

interface ListPayload {
  sessions: SessionSummary[];
  total_matched: number;
  counts: { all: number; claude: number; codex: number };
  workspaces: string[];
}

const app = new App({ name: "AI Sessions", version: "0.1.0" }, {});

const state = {
  allSessions: [] as SessionSummary[],
  counts: { all: 0, claude: 0, codex: 0 },
  workspaces: [] as string[],
  sourceFilter: "all" as "all" | "claude" | "codex",
  workspaceFilter: "",
  query: "",
  selectedKey: "",
  loadingList: false,
  loadingDetail: false,
  loadingOlder: false,
  detailCache: new Map<string, SessionDetail>(),
  detailError: "",
  showCommentary: true,
  mobileDetailOpen: false,
  hasToolResult: false,
};

function el<T extends HTMLElement>(id: string): T {
  const node = document.getElementById(id);
  if (!node) throw new Error(`Missing element #${id}`);
  return node as T;
}

function escapeHtml(str: string): string {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatMessageHtml(text: string): string {
  const blocks: string[] = [];
  const fenceRe = /```([a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;

  const formatInline = (segment: string): string => {
    return escapeHtml(segment)
      .replace(/`([^`\n]+)`/g, '<code class="inline-code">$1</code>')
      .replace(/\n/g, "<br />");
  };

  while ((match = fenceRe.exec(text)) !== null) {
    if (match.index > lastIndex) {
      blocks.push(formatInline(text.slice(lastIndex, match.index)));
    }
    const lang = match[1] ? `<div class="code-lang">${escapeHtml(match[1])}</div>` : "";
    const codeBody = escapeHtml(match[2].replace(/\n$/, ""));
    blocks.push(`<pre class="code-block">${lang}<code>${codeBody}</code></pre>`);
    lastIndex = fenceRe.lastIndex;
  }

  if (lastIndex < text.length) {
    blocks.push(formatInline(text.slice(lastIndex)));
  }

  return blocks.join("");
}

function formatTimestamp(iso: string): string {
  if (!iso) return "";
  const m = iso.match(/^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/);
  if (m) return `${m[1]} ${m[2]}`;
  return iso;
}

function sessionKey(s: { source: string; session_id: string }): string {
  return `${s.source}:${s.session_id}`;
}

let toastTimer: number | undefined;
function showToast(msg: string, isError = false): void {
  const toast = el<HTMLDivElement>("toast");
  toast.textContent = msg;
  toast.className = isError ? "toast toast-error" : "toast";
  toast.hidden = false;
  if (toastTimer) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    toast.hidden = true;
  }, 3000);
}

async function copyToClipboard(text: string, label: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text);
    showToast(`${label} 복사됨`);
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
    showToast(`${label} 복사됨`);
  }
}

function applyThemeContext(ctx?: McpUiHostContext): void {
  if (!ctx) return;
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
}

function getFilteredSessions(): SessionSummary[] {
  const q = state.query.trim().toLowerCase();
  const ws = state.workspaceFilter.toLowerCase();
  return state.allSessions.filter((s) => {
    if (state.sourceFilter !== "all" && s.source !== state.sourceFilter) return false;
    if (ws && (s.workspace || "").toLowerCase() !== ws) return false;
    if (!q) return true;
    return (
      (s.title || "").toLowerCase().includes(q) ||
      (s.preview || "").toLowerCase().includes(q) ||
      (s.workspace || "").toLowerCase().includes(q) ||
      (s.session_id || "").toLowerCase().includes(q)
    );
  });
}

function syncResponsiveLayout(): void {
  const master = el<HTMLElement>("master-pane");
  const detail = el<HTMLElement>("detail-pane");
  const isNarrow = window.innerWidth < 720;

  if (!isNarrow) {
    master.classList.remove("is-hidden");
    detail.classList.remove("is-hidden");
    return;
  }

  if (state.mobileDetailOpen) {
    master.classList.add("is-hidden");
    detail.classList.remove("is-hidden");
  } else {
    master.classList.remove("is-hidden");
    detail.classList.add("is-hidden");
  }
}

function renderFilterControls(): void {
  el<HTMLSpanElement>("count-all").textContent = String(state.counts.all);
  el<HTMLSpanElement>("count-claude").textContent = String(state.counts.claude);
  el<HTMLSpanElement>("count-codex").textContent = String(state.counts.codex);

  document.querySelectorAll<HTMLButtonElement>(".pill-btn").forEach((btn) => {
    const active = btn.dataset.source === state.sourceFilter;
    btn.classList.toggle("active", active);
  });

  const select = el<HTMLSelectElement>("workspace-select");
  const prev = state.workspaceFilter;
  const options = ['<option value="">모든 작업 폴더</option>'];
  for (const ws of state.workspaces) {
    const selected = ws === prev ? " selected" : "";
    options.push(`<option value="${escapeHtml(ws)}"${selected}>${escapeHtml(ws)}</option>`);
  }
  select.innerHTML = options.join("");
}

function renderSessionList(): void {
  const listEl = el<HTMLDivElement>("session-list");
  const filtered = getFilteredSessions();
  el<HTMLSpanElement>("matched-badge").textContent = `${filtered.length}개`;

  if (state.loadingList && state.allSessions.length === 0) {
    listEl.innerHTML = `<div class="empty-state">로컬 Claude / Codex 세션을 스캔하는 중...</div>`;
    return;
  }

  if (filtered.length === 0) {
    listEl.innerHTML = `<div class="empty-state">조건에 일치하는 세션이 없습니다.</div>`;
    return;
  }

  listEl.innerHTML = filtered
    .map((s) => {
      const key = sessionKey(s);
      const selected = key === state.selectedKey;
      const badgeClass = s.source === "claude" ? "badge badge-claude" : "badge badge-codex";
      return `
        <button type="button" class="session-card ${selected ? "selected" : ""}" data-key="${escapeHtml(key)}">
          <div class="session-card-top">
            <span class="${badgeClass}">${escapeHtml(s.source_label)}</span>
            <span class="meta-muted">${s.turn_count}턴 · ${escapeHtml(formatTimestamp(s.updated_at))}</span>
          </div>
          <div class="session-card-title">${escapeHtml(s.title)}</div>
          <div class="session-card-preview">${escapeHtml(s.preview)}</div>
          <div class="session-card-ws">${escapeHtml(s.workspace || "(작업 폴더 없음)")}</div>
        </button>
      `;
    })
    .join("");

  listEl.querySelectorAll<HTMLButtonElement>(".session-card").forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = btn.dataset.key || "";
      if (!key) return;
      void selectSession(key, true);
    });
  });
}

function renderDetailPane(): void {
  const body = el<HTMLDivElement>("detail-body");

  if (!state.selectedKey) {
    body.innerHTML = `
      <div class="empty-detail">
        좌측 목록에서 Claude Code 또는 Codex 세션을 선택하면<br />
        턴별 User / Assistant 메시지 블록을 확인할 수 있습니다.
      </div>
    `;
    return;
  }

  if (state.loadingDetail) {
    body.innerHTML = `<div class="empty-detail">대화 내역을 불러오는 중...</div>`;
    return;
  }

  if (state.detailError) {
    body.innerHTML = `<div class="empty-detail error-text">${escapeHtml(state.detailError)}</div>`;
    return;
  }

  const detail = state.detailCache.get(state.selectedKey);
  if (!detail) {
    body.innerHTML = `<div class="empty-detail">세션 상세 데이터를 찾을 수 없습니다.</div>`;
    return;
  }

  const caps = app.getHostCapabilities();
  const canSendMessage = Boolean(caps?.message);
  const canUpdateContext = Boolean(caps?.updateModelContext);

  const totalMessages = detail.total_messages ?? detail.turn_count ?? detail.messages.length;
  const loadedStart = detail.loaded_start ?? 0;
  const loadedEnd = detail.loaded_end ?? loadedStart + detail.messages.length;
  const hasOlder = Boolean(detail.has_older ?? loadedStart > 0);
  const olderCount = detail.older_count ?? loadedStart;

  const hasCommentary = detail.messages.some((m) => m.phase === "commentary");
  const visibleMessages = state.showCommentary
    ? detail.messages
    : detail.messages.filter((m) => m.phase !== "commentary");

  const blocksHtml = visibleMessages
    .map((m, idx) => {
      const isUser = m.role === "user";
      const roleLabel = isUser ? "User" : m.phase === "commentary" ? "Assistant · 진행" : "Assistant";
      const blockClass = isUser ? "msg-block msg-user" : "msg-block msg-assistant";
      const roleClass = isUser ? "role-pill role-user" : "role-pill role-assistant";
      const turnNo = m.turn_index ?? loadedStart + idx + 1;
      return `
        <article class="${blockClass}">
          <div class="msg-header">
            <div class="msg-header-left">
              <span class="${roleClass}">${escapeHtml(roleLabel)}</span>
              <span class="meta-muted">#${turnNo}${m.timestamp ? " · " + escapeHtml(formatTimestamp(m.timestamp)) : ""}</span>
            </div>
            <button type="button" class="btn-ghost copy-block-btn" data-idx="${idx}" data-turn="${turnNo}">블록 복사</button>
          </div>
          <div class="msg-content">${formatMessageHtml(m.content)}</div>
        </article>
      `;
    })
    .join("");

  const threadHeading = hasOlder
    ? `턴별 메시지 블록 (#${(loadedStart + 1).toLocaleString()}~#${loadedEnd.toLocaleString()} / 전체 ${totalMessages.toLocaleString()}개)`
    : `턴별 메시지 블록 (${visibleMessages.length.toLocaleString()}개)`;

  const loadOlderHtml = hasOlder
    ? `
      <div class="load-older-bar">
        <span class="meta-muted">
          이전 <strong>${olderCount.toLocaleString()}턴</strong>이 더 있습니다 (#${(loadedStart + 1).toLocaleString()} ~ #${loadedEnd.toLocaleString()} / 전체 ${totalMessages.toLocaleString()}턴 표시 중)
        </span>
        <button type="button" id="btn-load-older" class="btn-secondary" ${state.loadingOlder ? "disabled" : ""}>
          ${state.loadingOlder ? "불러오는 중..." : "이전 턴 더 불러오기"}
        </button>
      </div>
    `
    : "";

  const badgeClass = detail.source === "claude" ? "badge badge-claude" : "badge badge-codex";

  body.innerHTML = `
    <section class="detail-header-card">
      <div class="detail-title-row">
        <div>
          <div class="detail-badges">
            <span class="${badgeClass}">${escapeHtml(detail.source_label)}</span>
            <span class="meta-muted">${detail.turn_count}턴 · 최근 ${escapeHtml(formatTimestamp(detail.updated_at))}</span>
          </div>
          <h2 class="detail-title">${escapeHtml(detail.title)}</h2>
        </div>
      </div>

      <div class="detail-meta-grid">
        <div><span class="meta-label">작업 폴더:</span> <code>${escapeHtml(detail.workspace || "-")}</code></div>
        <div><span class="meta-label">Session ID:</span> <code>${escapeHtml(detail.session_id)}</code></div>
        <div class="meta-span-2"><span class="meta-label">원본 파일:</span> <code>${escapeHtml(detail.source_file)}</code></div>
      </div>

      <div class="action-bar">
        ${
          canSendMessage
            ? `<button type="button" id="btn-handoff-new" class="btn-primary">새 Antigravity 대화로 이어하기</button>`
            : ""
        }
        ${
          canUpdateContext
            ? `<button type="button" id="btn-attach-ctx" class="btn-secondary">현재 대화에 맥락 첨부</button>`
            : ""
        }
        <button type="button" id="btn-copy-summary" class="btn-secondary">이어하기 프롬프트 복사</button>
      </div>

      ${
        !canSendMessage && !canUpdateContext
          ? `<div class="hint-banner">사이드바 전체 화면에서는 채팅 전송 기능이 비활성화됩니다. 채팅 창 우측 사이드 패널 <strong>+ 메뉴 → AI Sessions</strong>에서 열면 클릭 한 번으로 새 대화로 이어할 수 있습니다.</div>`
          : ""
      }
    </section>

    <section class="thread-section">
      <div class="thread-toolbar">
        <h3>${threadHeading}</h3>
        ${
          hasCommentary
            ? `<label class="toggle-label"><input type="checkbox" id="toggle-commentary" ${state.showCommentary ? "checked" : ""} /> 중간 진행 메시지 포함</label>`
            : `<span class="meta-muted">요약 맥락만 Antigravity로 전달됩니다</span>`
        }
      </div>
      ${loadOlderHtml}
      <div class="msg-list">
        ${blocksHtml || `<div class="empty-state">표시할 메시지 블록이 없습니다.</div>`}
      </div>
    </section>
  `;

  const btnNew = document.getElementById("btn-handoff-new");
  if (btnNew) {
    btnNew.addEventListener("click", async () => {
      try {
        const res = await app.sendMessage({
          role: "user",
          content: [{ type: "text", text: detail.summary_handoff_prompt }],
          _meta: { "com.google.antigravity/message": { target: "new" } },
        } as unknown as Parameters<typeof app.sendMessage>[0]);

        if (res.isError) {
          showToast("호스트가 새 대화 생성을 거부했습니다.", true);
          return;
        }
        const meta = (res as Record<string, unknown>)["_meta"] as Record<string, Record<string, unknown>> | undefined;
        const convId = meta?.["com.google.antigravity/message"]?.conversationId;
        showToast(
          convId
            ? `새 Antigravity 대화 생성됨 (${String(convId).slice(0, 8)}…)`
            : "새 Antigravity 대화로 이어하기 완료"
        );
      } catch (err) {
        showToast(`이어하기 실패: ${String(err)}`, true);
      }
    });
  }

  const btnCtx = document.getElementById("btn-attach-ctx");
  if (btnCtx) {
    btnCtx.addEventListener("click", async () => {
      try {
        await app.updateModelContext({
          content: [{ type: "text", text: detail.summary_handoff_prompt }],
        });
        showToast("현재 대화의 다음 메시지에 세션 맥락이 첨부되었습니다.");
      } catch (err) {
        showToast(`맥락 첨부 실패: ${String(err)}`, true);
      }
    });
  }

  el<HTMLButtonElement>("btn-copy-summary").addEventListener("click", () => {
    void copyToClipboard(detail.summary_handoff_prompt, "이어하기 프롬프트");
  });

  const toggleCommentary = document.getElementById("toggle-commentary") as HTMLInputElement | null;
  if (toggleCommentary) {
    toggleCommentary.addEventListener("change", () => {
      state.showCommentary = toggleCommentary.checked;
      renderDetailPane();
    });
  }

  const btnLoadOlder = document.getElementById("btn-load-older") as HTMLButtonElement | null;
  if (btnLoadOlder) {
    btnLoadOlder.addEventListener("click", () => {
      void loadOlderTurns(state.selectedKey);
    });
  }

  body.querySelectorAll<HTMLButtonElement>(".copy-block-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.idx);
      const turnNo = Number(btn.dataset.turn || idx + 1);
      const msg = visibleMessages[idx];
      if (msg) {
        void copyToClipboard(msg.content, `#${turnNo} 메시지 블록`);
      }
    });
  });
}

function renderAll(): void {
  renderFilterControls();
  renderSessionList();
  renderDetailPane();
  syncResponsiveLayout();
}

async function refreshSessionList(): Promise<void> {
  state.loadingList = true;
  renderSessionList();
  try {
    const res = await app.callServerTool({
      name: "app_list_sessions",
      arguments: { limit: 300 },
    });
    const data = res.structuredContent as unknown as ListPayload | undefined;
    if (data && Array.isArray(data.sessions)) {
      applyListPayload(data);
    }
  } catch (err) {
    showToast(`목록 새로고침 실패: ${String(err)}`, true);
  } finally {
    state.loadingList = false;
    renderAll();
  }
}

function applyListPayload(data: ListPayload): void {
  state.allSessions = data.sessions || [];
  state.counts = data.counts || { all: state.allSessions.length, claude: 0, codex: 0 };
  state.workspaces = data.workspaces || [];

  if (!state.selectedKey && state.allSessions.length > 0) {
    const first = state.allSessions[0];
    void selectSession(sessionKey(first), false);
  }
}

async function selectSession(key: string, openMobile: boolean): Promise<void> {
  state.selectedKey = key;
  if (openMobile) state.mobileDetailOpen = true;
  state.detailError = "";
  state.loadingOlder = false;

  if (state.detailCache.has(key)) {
    renderAll();
    return;
  }

  const colonIdx = key.indexOf(":");
  if (colonIdx <= 0) return;
  const source = key.slice(0, colonIdx);
  const session_id = key.slice(colonIdx + 1);

  state.loadingDetail = true;
  renderAll();

  try {
    const res = await app.callServerTool({
      name: "app_get_session",
      arguments: { source, session_id },
    });
    if (res.isError) {
      state.detailError = "세션 내용을 불러오지 못했습니다.";
    } else if (res.structuredContent) {
      state.detailCache.set(key, res.structuredContent as unknown as SessionDetail);
    }
  } catch (err) {
    state.detailError = `세션 조회 오류: ${String(err)}`;
  } finally {
    state.loadingDetail = false;
    renderAll();
  }
}

async function loadOlderTurns(key: string): Promise<void> {
  const existing = state.detailCache.get(key);
  if (!existing || state.loadingOlder) return;
  const before = existing.loaded_start ?? 0;
  if (before <= 0) return;

  const colonIdx = key.indexOf(":");
  if (colonIdx <= 0) return;
  const source = key.slice(0, colonIdx);
  const session_id = key.slice(colonIdx + 1);

  const detailBody = el<HTMLDivElement>("detail-body");
  const prevScrollTop = detailBody.scrollTop;

  state.loadingOlder = true;
  renderDetailPane();
  detailBody.scrollTop = prevScrollTop;

  try {
    const res = await app.callServerTool({
      name: "app_get_session",
      arguments: { source, session_id, before },
    });
    if (res.isError || !res.structuredContent) {
      showToast("이전 턴을 불러오지 못했습니다.", true);
      return;
    }
    const chunk = res.structuredContent as unknown as SessionDetail;
    const olderMsgs = Array.isArray(chunk.messages) ? chunk.messages : [];
    const newStart = chunk.loaded_start ?? Math.max(0, before - olderMsgs.length);
    const merged: SessionDetail = {
      ...existing,
      messages: [...olderMsgs, ...existing.messages],
      loaded_start: newStart,
      loaded_end: existing.loaded_end ?? existing.total_messages ?? existing.turn_count,
      total_messages: chunk.total_messages ?? existing.total_messages ?? existing.turn_count,
      has_older: Boolean(chunk.has_older ?? newStart > 0),
      older_count: chunk.older_count ?? newStart,
    };
    state.detailCache.set(key, merged);
    if (olderMsgs.length > 0) {
      showToast(`이전 ${olderMsgs.length.toLocaleString()}턴 불러옴 (#${newStart + 1}~#${before})`);
    } else {
      showToast("더 이상 이전 턴이 없습니다.");
    }
  } catch (err) {
    showToast(`이전 턴 조회 오류: ${String(err)}`, true);
  } finally {
    state.loadingOlder = false;
    if (state.selectedKey === key) {
      renderDetailPane();
      detailBody.scrollTop = prevScrollTop;
    }
  }
}

// Register all handlers BEFORE connect()
app.ontoolinput = () => {
  if (!state.hasToolResult) {
    state.loadingList = true;
    renderSessionList();
  }
};

app.ontoolresult = (result) => {
  state.hasToolResult = true;
  state.loadingList = false;
  const sc = result.structuredContent as unknown as ListPayload | undefined;
  if (sc && Array.isArray(sc.sessions)) {
    applyListPayload(sc);
  }
  renderAll();
};

app.onhostcontextchanged = (ctx) => {
  applyThemeContext(ctx);
};

// Wire static DOM controls
el<HTMLInputElement>("search-input").addEventListener("input", (e) => {
  state.query = (e.target as HTMLInputElement).value;
  renderSessionList();
});

document.querySelectorAll<HTMLButtonElement>(".pill-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    const src = (btn.dataset.source || "all") as "all" | "claude" | "codex";
    state.sourceFilter = src;
    renderFilterControls();
    renderSessionList();
  });
});

el<HTMLSelectElement>("workspace-select").addEventListener("change", (e) => {
  state.workspaceFilter = (e.target as HTMLSelectElement).value;
  renderSessionList();
});

el<HTMLButtonElement>("refresh-btn").addEventListener("click", () => {
  state.detailCache.clear();
  void refreshSessionList();
});

el<HTMLButtonElement>("mobile-back-btn").addEventListener("click", () => {
  state.mobileDetailOpen = false;
  syncResponsiveLayout();
});

window.addEventListener("resize", syncResponsiveLayout);

async function boot(): Promise<void> {
  await app.connect();
  applyThemeContext(app.getHostContext());
  renderAll();

  // Fallback if opened without initial toolResult payload
  window.setTimeout(() => {
    if (!state.hasToolResult && state.allSessions.length === 0) {
      void refreshSessionList();
    }
  }, 250);
}

void boot();
