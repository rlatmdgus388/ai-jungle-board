"use strict";

const main = document.querySelector("#content");
const dateFormat = new Intl.DateTimeFormat("ko-KR", {
  dateStyle: "medium",
  timeZone: "Asia/Seoul",
});

function node(tag, className, value) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (value !== undefined) element.textContent = value;
  return element;
}

function postLink(post) {
  const link = node("a", "", post.title);
  link.href = "/posts/" + post.id;
  return link;
}

function dateLabel(iso) {
  const time = node("time", "", dateFormat.format(new Date(iso)));
  time.dateTime = iso;
  return time;
}

function tagsList(tags) {
  const container = node("div", "tags");
  for (const tag of tags) container.append(node("span", "tag", tag));
  return container;
}

async function api(url, payload) {
  const options = payload === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  };
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error?.message || "요청을 처리하지 못했습니다.");
  return data;
}

async function withStatus(button, status, action) {
  button.disabled = true;
  status.classList.remove("error");
  status.textContent = "처리 중…";
  try {
    await action();
    status.textContent = "";
  } catch (error) {
    status.classList.add("error");
    status.textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

function renderAI(result, panel) {
  panel.replaceChildren();
  const duplicateLabels = { low: "낮음", possible: "있음", high: "높음" };
  if (result.duplicate_level) {
    panel.append(node("p", "", "중복 가능성 · " + duplicateLabels[result.duplicate_level]));
  }
  if (result.answer) panel.append(node("p", "prose", result.answer));
  if (result.recommendation) panel.append(node("p", "prose", result.recommendation));
  if (result.suggested_title) panel.append(node("p", "", "추천 제목 · " + result.suggested_title));
  if (result.suggested_tags?.length) {
    panel.append(node("h3", "", "추천 태그"), tagsList(result.suggested_tags));
  }
  if (result.outline?.length) {
    const outline = node("ol", "references");
    for (const step of result.outline) outline.append(node("li", "", step));
    panel.append(node("h3", "", "본문 구성"), outline);
  }
  if (result.sources?.length) {
    const references = node("ul", "references");
    for (const source of result.sources) {
      const item = node("li");
      const link = postLink(source);
      link.textContent = "#" + source.id + " " + source.title;
      item.append(link);
      references.append(item);
    }
    panel.append(node("h3", "", "참고 게시글"), references);
  }
  if (result.tools?.length) panel.append(node("p", "muted", "사용한 도구 · " + result.tools.join(", ")));
  panel.hidden = false;
}

async function showBoard() {
  main.innerHTML = `
    <section class="hero">
      <h1>게시판</h1>
      <p>정글에서 배우고 막혔던 것들을 함께 나눠요.</p>
    </section>
    <section class="surface board" aria-labelledby="board-title">
      <div class="board-toolbar">
        <div class="board-heading"><h2 id="board-title">게시글</h2><span id="post-count" class="count" role="status"></span></div>
        <label class="search">
          <span class="visually-hidden">게시글 검색</span>
          <span aria-hidden="true">⌕</span>
          <input id="search" type="search" placeholder="제목, 작성자, 태그 검색">
        </label>
      </div>
      <div id="filters" class="filters" role="group" aria-label="주제 필터"></div>
      <div class="list-head" aria-hidden="true"><span>제목</span><span>작성자</span><span>작성일</span><span>댓글</span></div>
      <ul id="post-list" class="post-list"><li class="empty muted">불러오는 중…</li></ul>
    </section>`;

  const { posts } = await api("/api/posts");
  const search = document.querySelector("#search");
  const filters = document.querySelector("#filters");
  const count = document.querySelector("#post-count");
  const list = document.querySelector("#post-list");
  const topics = ["전체", "알고리즘", "운영체제", "네트워크", "데이터베이스", "AI", "프로젝트"];
  let activeTopic = "전체";

  function updateList() {
    const query = search.value.trim().toLocaleLowerCase("ko-KR");
    const visible = posts.filter(post =>
      (activeTopic === "전체" || post.tags.includes(activeTopic)) &&
      [post.title, post.author, ...post.tags].some(value => value.toLocaleLowerCase("ko-KR").includes(query))
    );
    count.textContent = visible.length + "개";
    list.replaceChildren();
    if (!visible.length) list.append(node("li", "empty muted", "조건에 맞는 게시글이 없습니다."));
    for (const post of visible) {
      const row = node("li", "post-row");
      const headline = node("div", "post-headline");
      headline.append(postLink(post), tagsList(post.tags));
      const comments = node("span", "comment-count", post.comment_count);
      comments.setAttribute("aria-label", "댓글 " + post.comment_count + "개");
      row.append(headline, node("span", "post-author", post.author), dateLabel(post.created_at), comments);
      list.append(row);
    }
  }

  for (const topic of topics) {
    const button = node("button", "filter", topic);
    button.type = "button";
    button.setAttribute("aria-pressed", String(topic === activeTopic));
    button.addEventListener("click", () => {
      activeTopic = topic;
      for (const filter of filters.children) filter.setAttribute("aria-pressed", String(filter === button));
      updateList();
    });
    filters.append(button);
  }

  search.addEventListener("input", updateList);
  updateList();
}

async function showPost(id) {
  const post = await api("/api/posts/" + id);
  document.title = post.title + " | 정글 게시판";
  main.innerHTML = `
    <div class="narrow">
      <a class="back" href="/">← 게시판 목록</a>
      <article class="surface reading">
        <h1 id="post-title"></h1>
        <div id="post-meta" class="meta"></div>
        <div id="post-body" class="prose"></div>
        <button type="button" id="summary-button" class="button secondary">AI 요약</button>
        <p id="summary-status" class="status" role="status"></p>
        <div id="summary-result" class="ai-result" aria-live="polite" hidden></div>
      </article>
      <section class="surface reading" aria-labelledby="comments-title">
        <h2 id="comments-title">댓글</h2>
        <ul id="comments" class="comments"></ul>
        <form id="comment-form" class="form">
          <label>작성자<input name="author" required maxlength="40" placeholder="닉네임"></label>
          <label>댓글<textarea name="body" rows="3" maxlength="2000" required placeholder="댓글을 입력해 주세요."></textarea></label>
          <div class="form-actions"><button class="button primary" type="submit">댓글 등록</button></div>
          <p id="comment-status" class="status" role="status"></p>
        </form>
      </section>
    </div>`;

  document.querySelector("#post-title").textContent = post.title;
  document.querySelector("#post-meta").append(node("span", "", post.author), dateLabel(post.created_at), tagsList(post.tags));
  document.querySelector("#post-body").textContent = post.body;

  const comments = document.querySelector("#comments");
  function showComments() {
    document.querySelector("#comments-title").textContent = "댓글 " + post.comments.length;
    comments.replaceChildren();
    if (!post.comments.length) comments.append(node("li", "muted", "첫 댓글을 남겨보세요."));
    for (const comment of post.comments) {
      const item = node("li", "comment");
      const meta = node("div", "meta");
      meta.append(node("strong", "", comment.author), dateLabel(comment.created_at));
      item.append(meta, node("p", "prose", comment.body));
      comments.append(item);
    }
  }

  showComments();
  const form = document.querySelector("#comment-form");
  form.addEventListener("submit", event => {
    event.preventDefault();
    const payload = Object.fromEntries(new FormData(form));
    withStatus(form.querySelector("button"), document.querySelector("#comment-status"), async () => {
      post.comments.push(await api("/api/posts/" + id + "/comments", payload));
      form.reset();
      showComments();
    });
  });

  const summary = document.querySelector("#summary-button");
  summary.addEventListener("click", () => {
    const panel = document.querySelector("#summary-result");
    panel.hidden = true;
    withStatus(summary, document.querySelector("#summary-status"), async () => {
      renderAI(await api("/api/posts/" + id + "/summary", {}), panel);
    });
  });
}

function showComposer() {
  document.title = "글 작성 | 정글 게시판";
  main.innerHTML = `
    <div class="narrow">
      <a class="back" href="/">← 게시판 목록</a>
      <section class="hero"><h1>글 작성</h1><p>질문이나 학습 내용을 게시판에 공유해 보세요.</p></section>
      <form id="post-form" class="surface reading form">
        <label>작성자<input name="author" required maxlength="40" placeholder="닉네임"></label>
        <label>제목<input name="title" required maxlength="120" placeholder="주제를 한 문장으로 적어 주세요."></label>
        <label>본문<textarea name="body" required rows="8" maxlength="10000" placeholder="공유하고 싶은 내용을 입력해 주세요."></textarea></label>
        <label>태그<input name="tags" aria-describedby="tag-help" placeholder="예: 운영체제, 스레드">
          <span id="tag-help" class="muted">쉼표로 구분해 최대 8개까지 입력할 수 있습니다.</span>
        </label>
        <div class="form-actions">
          <button type="button" class="button secondary" id="check-draft">AI로 점검</button>
          <button type="submit" class="button primary" id="save-post">게시글 저장</button>
        </div>
        <p id="draft-status" class="status" role="status"></p>
        <div id="draft-result" class="ai-result" aria-live="polite" hidden></div>
        <p id="save-status" class="status" role="status"></p>
      </form>
    </div>`;

  const form = document.querySelector("#post-form");
  function draft() {
    const values = Object.fromEntries(new FormData(form));
    values.tags = values.tags.split(",").map(tag => tag.trim()).filter(Boolean);
    return values;
  }

  form.addEventListener("submit", event => {
    event.preventDefault();
    withStatus(document.querySelector("#save-post"), document.querySelector("#save-status"), async () => {
      const saved = await api("/api/posts", draft());
      window.location.assign("/posts/" + saved.id);
    });
  });

  const check = document.querySelector("#check-draft");
  check.addEventListener("click", () => {
    const { title, body, tags } = draft();
    const panel = document.querySelector("#draft-result");
    const status = document.querySelector("#draft-status");
    panel.hidden = true;
    withStatus(check, status, async () => {
      if (!body.trim()) throw new Error("점검할 본문을 먼저 입력해 주세요.");
      renderAI(await api("/api/agent/run", {
        request: "초안의 중복 가능성을 확인하고 제목과 태그를 추천해 주세요.",
        title,
        body,
        tags,
      }), panel);
    });
  });
}

function showAssistant() {
  document.title = "AI 도우미 | 정글 게시판";
  main.innerHTML = `
    <div class="narrow">
      <section class="hero"><h1>AI 도우미</h1><p>게시판에 질문하거나 Agent에 글쓰기와 댓글 요약을 요청해 보세요.</p></section>
      <section class="surface reading">
        <form id="question-form" class="form">
          <label>처리 방식<select name="mode">
            <option value="rag">RAG 질문 답변</option>
            <option value="agent">Agent 요청</option>
          </select></label>
          <label>질문<textarea name="question" rows="4" required maxlength="2000" placeholder="예: 프로세스와 스레드의 차이를 설명한 글을 찾아줘."></textarea></label>
          <div class="form-actions"><button class="button primary" type="submit">질문하기</button></div>
          <p id="question-status" class="status" role="status"></p>
        </form>
      </section>
      <section class="surface reading" aria-labelledby="answer-title">
        <h2 id="answer-title">답변 및 참고 게시글</h2>
        <div id="question-result" class="ai-result" aria-live="polite"><p class="muted">질문을 보내면 답변이 여기에 표시됩니다.</p></div>
      </section>
    </div>`;

  const form = document.querySelector("#question-form");
  form.addEventListener("submit", event => {
    event.preventDefault();
    const question = form.elements.question.value.trim();
    const panel = document.querySelector("#question-result");
    panel.replaceChildren();
    withStatus(form.querySelector("button"), document.querySelector("#question-status"), async () => {
      if (!question) throw new Error("질문을 입력해 주세요.");
      const result = form.elements.mode.value === "agent"
        ? await api("/api/agent/run", { request: question })
        : await api("/api/rag/ask", { question });
      renderAI(result, panel);
    });
  });
}

async function start() {
  const path = window.location.pathname;
  const nav = path === "/assistant" ? "assistant" : "board";
  document.querySelector('[data-nav="' + nav + '"]').setAttribute("aria-current", path.startsWith("/posts/") ? "location" : "page");
  try {
    if (path === "/posts/new") {
      showComposer();
    } else if (path === "/assistant") {
      showAssistant();
    } else if (path.startsWith("/posts/")) {
      await showPost(path.split("/")[2]);
    } else {
      await showBoard();
    }
  } catch (error) {
    const back = node("a", "back", "← 게시판 목록");
    back.href = "/";
    const message = node("p", "error", error.message);
    message.setAttribute("role", "alert");
    main.replaceChildren(back, message);
  }
}

start();
