"""Flask 엔트리포인트. 페이지 라우트와 게시판 REST API를 제공한다.

Day 3~5에서 AI 기능을 붙일 때는 /api/ai/* 라우트를 별도 모듈(예: ai.py)로 추가하면 된다.
"""
from flask import Flask, jsonify, render_template, request

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # python-dotenv 미설치 시에도 Day 1 기능은 동작
    pass

import agent
import db
import llm_client
import rag

MAX_TITLE = 200
MAX_BODY = 10000
MAX_AUTHOR = 50
MAX_TAGS = 10
MAX_TAG_LEN = 30
MAX_COMMENT = 2000

app = Flask(__name__)
app.json.ensure_ascii = False
db.init_db()
rag.init_rag_tables()

#입력 오류용 예외. 핸들러가 400 응답으로 바꿉니다.
class ValidationError(Exception):
    pass

#문자열이고 공백이 아니며 최대 길이 이하인지 검사하고 strip한 값을 반환합니다.
def _required_str(data, key, max_len, label):
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{label}을(를) 입력해 주세요.")
    value = value.strip()
    if len(value) > max_len:
        raise ValidationError(f"{label}은(는) {max_len}자 이하여야 합니다.")
    return value

#태그를 리스트나 쉼표 문자열로 받아 # 제거, 공백/중복 제거, 
#길이(30자)·개수(10개) 제한을 적용합니다.
def _parse_tags(raw):
    """태그는 문자열 배열 또는 쉼표 구분 문자열을 허용한다."""
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, list) or not all(isinstance(t, str) for t in raw):
        raise ValidationError("태그는 문자열 배열 또는 쉼표로 구분된 문자열이어야 합니다.")
    tags = []
    for t in raw:
        t = t.strip().lstrip("#")
        if not t or t in tags:
            continue
        if len(t) > MAX_TAG_LEN:
            raise ValidationError(f"태그는 각각 {MAX_TAG_LEN}자 이하여야 합니다.")
        tags.append(t)
    if len(tags) > MAX_TAGS:
        raise ValidationError(f"태그는 최대 {MAX_TAGS}개까지 입력할 수 있습니다.")
    return tags

#요청 본문이 JSON 객체인지 확인합니다.
def _json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValidationError("JSON 형식의 요청 본문이 필요합니다.")
    return data

#입력이 잘못됬을때 Bad Request를 반환하는 ValidationError 핸들러. 
@app.errorhandler(ValidationError)
def handle_validation_error(e):
    return jsonify(error=str(e)), 400

#404 Not Found 핸들러. 주소가 /api/로 시작하면 JSON으로, 아니면 HTML로 응답합니다.
@app.errorhandler(404)
def handle_404(e):
    if request.path.startswith("/api/"):
        return jsonify(error="요청한 리소스를 찾을 수 없습니다."), 404
    return e


# ---------- 페이지 (SPA: 화면 전환은 static/app.js의 해시 라우터가 담당) ----------
#index.html을 내려줍니다.
@app.get("/")
def index():
    return render_template("index.html")

#글·댓글 저장 후 임베딩을 갱신합니다. 
#실패해도 예외를 삼키고 경고만 남겨서 저장은 성공으로 유지합니다.
def _reindex(post_id):
    """새 글/댓글이 생기면 임베딩을 갱신한다. 실패해도 글 저장은 성공으로 둔다."""
    try:
        rag.index_post(post_id)
    except Exception as e:  # noqa: BLE001
        app.logger.warning("임베딩 갱신 실패 (post %s): %s", post_id, e)

# 502(Gemini 실패) 핸들러.
@app.errorhandler(llm_client.LLMError)
def handle_llm_error(e):
    return jsonify(error=f"AI 호출에 실패했습니다: {e}"), 502


# ---------- API ----------
#db.list_posts()를 호출해 글 목록을 JSON으로 반환합니다.
@app.get("/api/posts")
def api_list_posts():
    return jsonify(db.list_posts())

#db.get_post()를 호출해 글 1개를 JSON으로 반환합니다. 없으면 404
@app.get("/api/posts/<int:post_id>")
def api_get_post(post_id):
    post = db.get_post(post_id)
    if post is None:
        return jsonify(error="게시글을 찾을 수 없습니다."), 404
    return jsonify(post)

#검증 → db.create_post → _reindex → 201
@app.post("/api/posts")
def api_create_post():
    data = _json_body()
    title = _required_str(data, "title", MAX_TITLE, "제목")
    body = _required_str(data, "body", MAX_BODY, "본문")
    author = _required_str(data, "author", MAX_AUTHOR, "작성자")
    tags = _parse_tags(data.get("tags"))
    post_id = db.create_post(title, body, author, tags)
    _reindex(post_id)
    return jsonify(db.get_post(post_id)), 201

#글 존재 확인 → 검증 → 저장 → _reindex → 201
@app.post("/api/posts/<int:post_id>/comments")
def api_create_comment(post_id):
    if not db.post_exists(post_id):
        return jsonify(error="게시글을 찾을 수 없습니다."), 404
    data = _json_body()
    author = _required_str(data, "author", MAX_AUTHOR, "작성자")
    body = _required_str(data, "body", MAX_COMMENT, "댓글 내용")
    comment_id = db.create_comment(post_id, author, body)
    _reindex(post_id)
    return jsonify(db.get_comment(comment_id)), 201

#질문 검증 → rag.ask
@app.post("/api/rag/ask")
def api_rag_ask():
    data = _json_body()
    question = _required_str(data, "question", 500, "질문")
    return jsonify(rag.ask(question))

#rag.summarize_post 게시글 요약
@app.post("/api/posts/<int:post_id>/summarize")
def api_summarize(post_id):
    summary = rag.summarize_post(post_id)
    if summary is None:
        return jsonify(error="게시글을 찾을 수 없습니다."), 404
    return jsonify(post_id=post_id, summary=summary)


@app.post("/api/agent/run")
def api_agent_run():
    data = _json_body()
    request_text = _required_str(data, "request", 1000, "요청")
    draft = data.get("draft")
    if draft is not None:
        if not isinstance(draft, dict):
            raise ValidationError("draft는 객체여야 합니다.")
        draft = {"title": str(draft.get("title") or "")[:MAX_TITLE],
                 "body": str(draft.get("body") or "")[:MAX_BODY],
                 "tags": draft.get("tags") or []}
    post_id = data.get("post_id")
    if post_id is not None and (isinstance(post_id, bool) or not isinstance(post_id, int)):
        raise ValidationError("post_id는 정수여야 합니다.")
    return jsonify(agent.run_agent(request_text, draft=draft, post_id=post_id))


if __name__ == "__main__":
    app.run(debug=True, port=5000)
