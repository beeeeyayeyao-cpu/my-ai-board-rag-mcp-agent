// 정글 게시판 프론트엔드: 해시 라우터 + fetch 기반 API 호출 (Vanilla JS)
const app = document.getElementById("app");

// ---------- 공통 유틸 ----------
async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `요청 실패 (${res.status})`);
  return data;
}

function mount(templateId) {
  const node = document.getElementById(templateId).content.cloneNode(true);
  app.replaceChildren(node);
  return app;
}

const $ = (root, sel) => root.querySelector(sel);

function formatDate(iso) {
  const d = new Date(iso);
  if (isNaN(d)) return iso;
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}.${pad(d.getMonth() + 1)}.${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function renderTags(container, tags) {
  container.replaceChildren(
    ...tags.map((t) => {
      const span = document.createElement("span");
      span.className = "tag";
      span.textContent = `#${t}`;
      return span;
    })
  );
}

let toastTimer;
function toast(message) {
  const el = document.getElementById("toast");
  el.textContent = message;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 2500);
}

function showAiPlaceholder(box, message) {
  box.hidden = false;
  box.textContent = message;
  toast(message);
}

// ---------- 1) 목록 ----------
async function renderList() {
  const root = mount("tpl-list");
  const list = $(root, "[data-list]");
  list.innerHTML = '<li class="muted">불러오는 중...</li>';
  try {
    const posts = await api("/api/posts");
    $(root, "[data-count]").textContent = `전체 ${posts.length}개`;
    list.replaceChildren(
      ...posts.map((p) => {
        const li = document.createElement("li");
        li.className = "post-item";
        const a = document.createElement("a");
        a.href = `#/posts/${p.id}`;
        a.className = "post-title";
        a.textContent = p.title;
        const meta = document.createElement("div");
        meta.className = "meta";
        meta.textContent = `${p.author} · ${formatDate(p.created_at)}`;
        const tags = document.createElement("div");
        tags.className = "tags";
        renderTags(tags, p.tags);
        li.append(a, tags, meta);
        return li;
      })
    );
    if (!posts.length) list.innerHTML = '<li class="muted">아직 게시글이 없습니다.</li>';
  } catch (e) {
    list.innerHTML = "";
    const li = document.createElement("li");
    li.className = "error";
    li.textContent = e.message;
    list.append(li);
  }
}

// ---------- 2) 상세 ----------
function renderComments(ul, countEl, comments) {
  countEl.textContent = `(${comments.length})`;
  ul.replaceChildren(
    ...comments.map((c) => {
      const li = document.createElement("li");
      const meta = document.createElement("div");
      meta.className = "meta";
      meta.textContent = `${c.author} · ${formatDate(c.created_at)}`;
      const body = document.createElement("p");
      body.textContent = c.body;
      li.append(meta, body);
      return li;
    })
  );
}

async function renderDetail(id) {
  const root = mount("tpl-detail");
  let post;
  try {
    post = await api(`/api/posts/${id}`);
  } catch (e) {
    app.innerHTML = "";
    const p = document.createElement("p");
    p.className = "error";
    p.textContent = e.message;
    const back = document.createElement("a");
    back.href = "#/";
    back.textContent = "← 목록으로";
    app.append(p, back);
    return;
  }

  $(root, "[data-title]").textContent = post.title;
  $(root, "[data-author]").textContent = post.author;
  $(root, "[data-date]").textContent = formatDate(post.created_at);
  $(root, "[data-body]").textContent = post.body;
  renderTags($(root, "[data-tags]"), post.tags);

  const ul = $(root, "[data-comments]");
  const countEl = $(root, "[data-comment-count]");
  const comments = [...post.comments];
  renderComments(ul, countEl, comments);

  $(root, "[data-ai-summary]").addEventListener("click", () =>
    showAiPlaceholder($(root, "[data-ai-box]"), "추후 AI 요약 기능이 연결됩니다.")
  );

  const form = $(root, "[data-comment-form]");
  const errEl = $(form, "[data-error]");
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    errEl.textContent = "";
    const btn = form.querySelector("button[type=submit]");
    btn.disabled = true;
    try {
      const comment = await api(`/api/posts/${id}/comments`, {
        method: "POST",
        body: JSON.stringify({ author: form.author.value, body: form.body.value }),
      });
      comments.push(comment);
      renderComments(ul, countEl, comments);
      form.body.value = "";
      toast("댓글이 등록되었습니다.");
    } catch (e) {
      errEl.textContent = e.message;
    } finally {
      btn.disabled = false;
    }
  });
}

// ---------- 3) 작성 ----------
function renderNew() {
  const root = mount("tpl-new");
  const form = $(root, "[data-post-form]");
  const errEl = $(form, "[data-error]");

  $(form, "[data-ai-check]").addEventListener("click", () =>
    showAiPlaceholder($(form, "[data-ai-box]"), "추후 Agent 점검 기능이 연결됩니다.")
  );

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    errEl.textContent = "";
    const btn = form.querySelector("button[type=submit]");
    btn.disabled = true;
    try {
      const post = await api("/api/posts", {
        method: "POST",
        body: JSON.stringify({
          title: form.title.value,
          author: form.author.value,
          body: form.body.value,
          tags: form.tags.value,
        }),
      });
      toast("게시글이 저장되었습니다.");
      location.hash = `#/posts/${post.id}`;
    } catch (e) {
      errEl.textContent = e.message;
      btn.disabled = false;
    }
  });
}

// ---------- 4) AI 도우미 (Day 1: UI 틀) ----------
function renderAssistant() {
  const root = mount("tpl-assistant");
  const form = $(root, "[data-ask-form]");
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const answer = $(root, "[data-answer]");
    answer.textContent = "추후 AI 답변 기능이 연결됩니다.";
    toast("추후 AI 답변 기능이 연결됩니다.");
  });
}

// ---------- 라우터 ----------
function route() {
  const hash = location.hash || "#/";
  let m;
  let nav = "list";
  if ((m = hash.match(/^#\/posts\/(\d+)$/))) {
    renderDetail(m[1]);
  } else if (hash === "#/new") {
    nav = "new";
    renderNew();
  } else if (hash === "#/assistant") {
    nav = "assistant";
    renderAssistant();
  } else {
    renderList();
  }
  document.querySelectorAll("[data-nav]").forEach((a) =>
    a.classList.toggle("active", a.dataset.nav === nav)
  );
  window.scrollTo(0, 0);
}

window.addEventListener("hashchange", route);
route();
