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

  const summaryBtn = $(root, "[data-ai-summary]");
  summaryBtn.addEventListener("click", async () => {
    const box = $(root, "[data-ai-box]");
    box.hidden = false;
    box.textContent = "요약 중입니다...";
    summaryBtn.disabled = true;
    try {
      const res = await api(`/api/posts/${id}/summarize`, { method: "POST" });
      box.textContent = res.summary;
      box.style.whiteSpace = "pre-wrap";
    } catch (e) {
      box.textContent = e.message;
    } finally {
      summaryBtn.disabled = false;
    }
  });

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

// ---------- [AI로 점검] 결과 표시 ----------
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  Object.assign(node, props);
  node.append(...children);
  return node;
}

function renderCheckResult(box, res, form) {
  const sections = [];
  const add = (label, ...content) =>
    sections.push(el("div", { className: "check-item" }, el("h3", { textContent: label }), ...content));

  // 1) 중복 가능성
  const dup = res.duplicate;
  add("1. 중복 가능성",
    el("p", { textContent: dup
      ? `${dup.is_duplicate ? "중복 가능성이 높습니다" : "중복 가능성은 낮습니다"} (최고 유사도 ${dup.top_score})`
      : "판단하지 못했습니다." }));

  // 2) 관련 게시글
  const ul = el("ul", { className: "ref-list" });
  (res.related_posts || []).forEach((p) => {
    const a = el("a", { href: `#/posts/${p.post_id}`, textContent: `#${p.post_id} ${p.title}`, target: "_blank" });
    ul.append(el("li", {}, a, el("span", { className: "muted", textContent: p.score ? ` (유사도 ${p.score})` : "" })));
  });
  if (!ul.children.length) ul.append(el("li", { className: "muted", textContent: "관련 게시글이 없습니다." }));
  add("2. 관련 게시글", ul);

  // 3) 새 글 vs 기존 글 댓글
  const rec = res.recommendation;
  const recText = !rec || rec.action === "none" ? "제안 없음"
    : rec.action === "comment" ? `기존 글 #${rec.target_post_id}에 댓글로 남기는 것을 권장합니다.`
    : "새 글로 작성하는 것을 권장합니다.";
  const recNode = el("p", { textContent: `${recText} ${rec && rec.reason ? "— " + rec.reason : ""}` });
  const recBlock = [recNode];
  if (rec && rec.action === "comment" && rec.target_post_id) {
    recBlock.push(el("a", { className: "btn", href: `#/posts/${rec.target_post_id}`, textContent: "해당 글로 이동" }));
  }
  add("3. 새 글 작성 vs 기존 글 댓글", ...recBlock);

  // 4) 개선된 제목
  const titleBlock = [el("p", { textContent: res.improved_title || "제안된 제목이 없습니다." })];
  if (res.improved_title) {
    titleBlock.push(el("button", { type: "button", className: "btn", textContent: "제목에 적용",
      onclick: () => { form.title.value = res.improved_title; toast("제목을 적용했습니다."); } }));
  }
  add("4. 개선된 제목", ...titleBlock);

  // 5) 추천 태그 (클릭하면 태그 입력란에 추가)
  const tagWrap = el("div", { className: "tags" });
  (res.suggested_tags || []).forEach((t) => {
    tagWrap.append(el("button", { type: "button", className: "tag tag-btn", textContent: `+ ${t}`,
      onclick: () => {
        const cur = form.tags.value.split(",").map((x) => x.trim()).filter(Boolean);
        if (!cur.includes(t)) cur.push(t);
        form.tags.value = cur.join(", ");
      } }));
  });
  if (!tagWrap.children.length) tagWrap.textContent = "추천 태그가 없습니다.";
  add("5. 추천 태그 (클릭해서 추가)", tagWrap);

  // 6) 사용한 Tool
  add("6. 사용한 Tool", el("p", { textContent: (res.used_tools || []).join(", ") || "없음" }));

  const head = el("p", { className: "check-answer", textContent: res.answer });
  const fail = res.failures && res.failures.length
    ? el("p", { className: "error", textContent: "일부 실패: " + res.failures.join("; ") }) : "";
  box.replaceChildren(head, ...sections, fail);
}

// ---------- 3) 작성 ----------
function renderNew() {
  const root = mount("tpl-new");
  const form = $(root, "[data-post-form]");
  const errEl = $(form, "[data-error]");

  const checkBtn = $(form, "[data-ai-check]");
  checkBtn.addEventListener("click", async () => {
    const box = $(form, "[data-ai-box]");
    errEl.textContent = "";
    if (!form.title.value.trim() || !form.body.value.trim()) {
      errEl.textContent = "점검하려면 제목과 본문을 먼저 입력해 주세요.";
      return;
    }
    box.hidden = false;
    box.className = "ai-box";
    box.textContent = "Agent가 글을 점검하는 중입니다... (10~30초 걸릴 수 있습니다)";
    checkBtn.disabled = true;
    try {
      const res = await api("/api/agent/run", {
        method: "POST",
        body: JSON.stringify({
          request: "작성 중인 글을 점검해줘",
          draft: { title: form.title.value, body: form.body.value, tags: form.tags.value },
        }),
      });
      renderCheckResult(box, res, form);
    } catch (e) {
      box.textContent = e.message;
    } finally {
      checkBtn.disabled = false;
    }
  });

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

// ---------- 4) AI 도우미 ----------
function renderAssistant() {
  const root = mount("tpl-assistant");
  const form = $(root, "[data-ask-form]");
  const answer = $(root, "[data-answer]");
  const refs = $(root, "[data-refs]");
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const btn = form.querySelector("button[type=submit]");
    btn.disabled = true;
    answer.classList.add("muted");
    answer.textContent = "답변을 생성하는 중입니다...";
    refs.replaceChildren();
    try {
      const res = await api("/api/rag/ask", {
        method: "POST",
        body: JSON.stringify({ question: form.question.value }),
      });
      answer.classList.remove("muted");
      answer.textContent = res.answer;
      if (!res.sources.length) {
        const li = document.createElement("li");
        li.className = "muted";
        li.textContent = "참고할 게시글이 없습니다.";
        refs.append(li);
      }
      res.sources.forEach((src) => {
        const li = document.createElement("li");
        const a = document.createElement("a");
        a.href = `#/posts/${src.post_id}`;
        a.textContent = `#${src.post_id} ${src.title}`;
        const score = document.createElement("span");
        score.className = "muted";
        score.textContent = ` (유사도 ${src.score})`;
        li.append(a, score);
        refs.append(li);
      });
    } catch (e) {
      answer.classList.remove("muted");
      answer.textContent = e.message;
    } finally {
      btn.disabled = false;
    }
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
