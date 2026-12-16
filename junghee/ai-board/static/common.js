// 공통 유틸: fetch 래퍼, 이스케이프, Agent 실행 결과 렌더링
const $ = (sel) => document.querySelector(sel);

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function api(url, opts = {}) {
  const init = { method: opts.method || "GET", headers: {} };
  if (opts.body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(opts.body);
  }
  const res = await fetch(url, init);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const e = data.error || {};
    throw new Error([e.message || `요청 실패 (${res.status})`, ...(e.details || [])].join(" · "));
  }
  return data;
}

const tagChips = (tags) => (tags || []).map((t) => `<a class="chip" href="/?tag=${encodeURIComponent(t)}">${esc(t)}</a>`).join(" ");
const fmtDate = (iso) => (iso || "").replace("T", " ").slice(0, 16);
// 답변 속 [#12] 를 게시글 링크로
const linkify = (html) => html.replace(/\[#(\d+)\]/g, '<a href="/posts/$1">[#$1]</a>');

function refList(refs) {
  return (refs || []).map((r) =>
    `<li><a href="/posts/${r.id}">#${r.id} ${esc(r.title)}</a> <span class="muted">${esc(r.how || "")}${r.read ? " · Agent가 직접 읽음" : ""}</span></li>`
  ).join("") || `<li class="muted">참고한 게시글이 없습니다.</li>`;
}

function renderRun(run, { refsInline = true } = {}) {
  const steps = run.steps.map((s) => `
    <li><b>step ${s.step}</b> <span class="muted">${esc(s.stop_reason)} · ${s.llm_ms}ms</span>
      ${s.thought ? `<div class="thought">${esc(s.thought)}</div>` : ""}
      ${s.note ? `<div class="warn">${esc(s.note)}</div>` : ""}
      ${s.calls.map((c) => `<div class="call ${c.ok ? "ok" : "fail"}">
          ${c.ok ? "✅" : c.blocked ? "⛔" : "❌"} <code>${esc(c.tool)}(${esc(JSON.stringify(c.input))})</code>
          <details><summary>결과</summary><pre>${esc(c.output_preview)}</pre></details></div>`).join("")}
    </li>`).join("");
  return `
    <p><span class="chip">${esc(run.request_type_name)}</span> <span class="chip ${run.mode}">${{claude: "Claude", gemini: "Gemini", offline: "offline 규칙"}[run.mode] || run.mode}</span>
       <span class="muted">run #${run.run_id} · 종료: ${esc(run.stopped_by)}</span></p>
    <div class="body answer">${linkify(esc(run.answer))}</div>
    <p><b>사용한 tool</b>: ${run.used_tools.map((t) => `<code>${esc(t)}</code>`).join(" → ") || "없음"}</p>
    ${run.failures.length ? `<p class="warn">실패 ${run.failures.length}건: ${run.failures.map((f) => esc(f.tool + " " + f.error.code)).join(", ")}</p>` : ""}
    ${refsInline ? `<h3>참고 게시글</h3><ul class="refs">${refList(run.references)}</ul>` : ""}
    <details><summary>Agent 실행 과정 (${run.steps.length}단계)</summary><ol class="steps">${steps}</ol></details>`;
}

// 상단 상태 표시 + 목록 페이지 ?tag= 지원
(async () => {
  try {
    const s = await api("/api/status");
    $("#status").textContent = `${s.llm_mode === "offline" ? "offline 모드 (API 키 없음)" : s.model} · ${s.embedder} · 글 ${s.posts} / chunk ${s.chunks}`;
    $("#status").classList.add(s.llm_mode);
  } catch { $("#status").textContent = "서버 연결 실패"; }
  const tag = new URLSearchParams(location.search).get("tag");
  if (tag && $("#tag")) {
    const wait = setInterval(() => {
      if ($("#tag").options.length > 1) { clearInterval(wait); $("#tag").value = tag; $("#filterForm").requestSubmit(); }
    }, 100);
  }
})();
