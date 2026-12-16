"""MCP 스타일 Tool 모듈.

각 Tool은 (이름, 설명, 파라미터 JSON 스키마, 실행 함수)로 TOOLS에 등록된다.
call_tool()을 통해서만 호출하며, 공통으로 다음을 보장한다.
  1) 입력값 검증 (누락/타입/범위/존재하지 않는 ID)
  2) 표준 응답: 성공 {"ok": True, "result": ...}, 실패 {"ok": False, "error": "사유"}
  3) 호출 로그: logs/mcp_calls.log (JSON Lines)
"""
import json
import os
import re
from datetime import datetime

import db
import llm_client
import rag

LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
LOG_PATH = os.path.join(LOG_DIR, "mcp_calls.log")
DUPLICATE_SCORE = 0.78   # 이 이상이면 중복 가능성이 높다고 본다 (거의 같은 제목 0.80, 무관 0.67 이하로 실측)
RELATED_MIN_SCORE = 0.62


class ToolError(Exception):
    """Tool 내부에서 사용자에게 보여줄 오류 사유를 전달한다."""


# ---------- 검증 유틸 ----------
#필수, 타입, 범위를 검사합니다. bool은 int의 하위 타입이라 따로 걸러냅니다.
def _int(args, key, required=True, minimum=None, maximum=None, default=None):
    v = args.get(key, default)
    if v is None:
        if required:
            raise ToolError(f"'{key}'은(는) 필수입니다.")
        return None
    if isinstance(v, bool) or not isinstance(v, int):
        raise ToolError(f"'{key}'은(는) 정수여야 합니다.")
    if minimum is not None and v < minimum:
        raise ToolError(f"'{key}'은(는) {minimum} 이상이어야 합니다.")
    if maximum is not None and v > maximum:
        raise ToolError(f"'{key}'은(는) {maximum} 이하여야 합니다.")
    return v

#필수, 공백 불가, 타입, 최대 길이를 검사합니다.
def _str(args, key, required=True, max_len=10000):
    v = args.get(key)
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise ToolError(f"'{key}'은(는) 필수이며 비어 있을 수 없습니다.")
        return None
    if not isinstance(v, str):
        raise ToolError(f"'{key}'은(는) 문자열이어야 합니다.")
    v = v.strip()
    if len(v) > max_len:
        raise ToolError(f"'{key}'은(는) {max_len}자 이하여야 합니다.")
    return v

#YYYY-MM-DD 형식을 strptime으로 검사합니다.
def _date(args, key):
    v = _str(args, key, required=False, max_len=10)
    if v is None:
        return None
    try:
        datetime.strptime(v, "%Y-%m-%d")
    except ValueError:
        raise ToolError(f"'{key}'은(는) YYYY-MM-DD 형식이어야 합니다.")
    return v

#글이 없으면 ToolError를 던집니다.
def _existing_post(post_id):
    post = db.get_post(post_id)
    if post is None:
        raise ToolError(f"id={post_id} 게시글이 존재하지 않습니다.")
    return post

#LLM 응답에서 {...}/[...]를 정규식으로 뽑아 JSON으로 해석합니다.
def _parse_json_block(text):
    m = re.search(r"\{.*\}|\[.*\]", text, re.S)
    if not m:
        raise ToolError("모델 응답을 JSON으로 해석하지 못했습니다.")
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        raise ToolError("모델 응답을 JSON으로 해석하지 못했습니다.")


# ---------- Tool 구현 ----------
#키워드, 태그, 기간 중 하나 이상이 필요합니다. 최신순 글을 돌며 날짜, 태그, 키워드(제목+본문, 소문자 비교)로
#거르고 limit개에서 멈춥니다. LLM을 쓰지 않습니다.
def search_posts(args):
    keyword = _str(args, "keyword", required=False, max_len=100)
    tag = _str(args, "tag", required=False, max_len=30)
    date_from, date_to = _date(args, "date_from"), _date(args, "date_to")
    limit = _int(args, "limit", required=False, minimum=1, maximum=50, default=10)
    if not any([keyword, tag, date_from, date_to]):
        raise ToolError("keyword, tag, date_from, date_to 중 하나 이상이 필요합니다.")
    if date_from and date_to and date_from > date_to:
        raise ToolError("date_from이 date_to보다 늦을 수 없습니다.")

    results = []
    for p in db.list_posts():
        day = p["created_at"][:10]
        if date_from and day < date_from:
            continue
        if date_to and day > date_to:
            continue
        if tag and tag.lstrip("#") not in p["tags"]:
            continue
        if keyword:
            full = db.get_post(p["id"])
            hay = (full["title"] + " " + full["body"]).lower()
            if keyword.lower() not in hay:
                continue
        results.append(p)
        if len(results) >= limit:
            break
    return {"count": len(results), "posts": results}

#id 검증 후 글과 댓글을 반환합니다.
def get_post(args):
    post_id = _int(args, "post_id", minimum=1)
    return _existing_post(post_id)

#rag.summarize_post를 호출합니다. 제목도 같이 반환합니다(요약이 제목을 지어내던 문제를 막으려고).
def summarize_thread(args):
    post_id = _int(args, "post_id", minimum=1)
    post = _existing_post(post_id)
    return {"post_id": post_id, "title": post["title"], "summary": rag.summarize_post(post_id)}

#기존 태그 목록을 프롬프트에 주고 2~4개를 JSON 배열로 받아 정리합니다(# 제거, 중복 제거, 최대 5개).
def suggest_tags(args):
    title = _str(args, "title", max_len=200)
    body = _str(args, "body", required=False) or ""
    existing = sorted({t for p in db.list_posts() for t in p["tags"]})
    prompt = (
        "게시글에 어울리는 태그를 2~4개 추천하라. 가능하면 아래 [기존 태그]에서 고르고, "
        "꼭 필요할 때만 짧은 새 태그를 만든다. 오직 JSON 배열(문자열)만 출력한다. 예: [\"운영체제\",\"스레드\"]\n\n"
        f"[기존 태그] {', '.join(existing)}\n[제목] {title}\n[본문] {body[:1500]}"
    )
    tags = _parse_json_block(llm_client.generate_text(prompt, temperature=0.2))
    if not isinstance(tags, list):
        raise ToolError("태그 추천 결과 형식이 올바르지 않습니다.")
    clean = []
    for t in tags:
        t = str(t).strip().lstrip("#")
        if t and t not in clean and len(t) <= 30:
            clean.append(t)
    return {"tags": clean[:5]}

#제목+본문 800자를 rag.search(min_score=0)로 검색합니다. 
#0.62 이상은 관련 글, 최고 점수가 0.78 이상이면 중복입니다. 
#임베딩만 쓰고 생성 모델은 안 씁니다. 
def detect_duplicate(args):
    title = _str(args, "title", max_len=200)
    body = _str(args, "body", required=False) or ""
    hits = rag.search(f"{title}\n{body[:800]}", k=3, min_score=0)
    related = [{"post_id": h["post_id"], "title": h["title"], "score": round(h["score"], 3)}
               for h in hits if h["score"] >= RELATED_MIN_SCORE]
    top = related[0]["score"] if related else 0.0
    return {"is_duplicate": top >= DUPLICATE_SCORE, "top_score": top, "similar_posts": related}

#주제와 메모로 {title, body, tags} 초안을 생성합니다. 저장은 하지 않습니다.
def create_post_draft(args):
    topic = _str(args, "topic", max_len=200)
    notes = _str(args, "notes", required=False, max_len=2000) or ""
    prompt = (
        "개발 학습 게시판에 올릴 글의 초안을 한국어로 작성하라. 오직 JSON 객체만 출력한다: "
        "{\"title\": 문자열, \"body\": 문자열, \"tags\": [문자열]}\n"
        f"주제: {topic}\n메모: {notes}"
    )
    d = _parse_json_block(llm_client.generate_text(prompt, temperature=0.5))
    if not isinstance(d, dict) or not d.get("title") or not d.get("body"):
        raise ToolError("초안 형식이 올바르지 않습니다.")
    return {"title": str(d["title"]).strip(), "body": str(d["body"]).strip(),
            "tags": [str(t).strip().lstrip("#") for t in d.get("tags", [])][:5]}

#rag.ask를 그대로 호출합니다.
def ask_board(args):
    question = _str(args, "question", max_len=500)
    return rag.ask(question)


# ---------- 등록부 ----------
#이름 → {설명, 파라미터 JSON 스키마, 실행 함수} 딕셔너리.
def _schema(props, required):
    return {"type": "object", "properties": props, "required": required}


TOOLS = {
    "search_posts": {
        "description": "키워드/태그/기간으로 게시글을 검색한다. 하나 이상의 조건이 필요하다.",
        "parameters": _schema({
            "keyword": {"type": "string"}, "tag": {"type": "string"},
            "date_from": {"type": "string", "description": "YYYY-MM-DD"},
            "date_to": {"type": "string", "description": "YYYY-MM-DD"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50},
        }, []),
        "fn": search_posts,
    },
    "get_post": {
        "description": "게시글 ID로 본문과 댓글을 조회한다.",
        "parameters": _schema({"post_id": {"type": "integer", "minimum": 1}}, ["post_id"]),
        "fn": get_post,
    },
    "summarize_thread": {
        "description": "게시글과 댓글 전체를 요약한다.",
        "parameters": _schema({"post_id": {"type": "integer", "minimum": 1}}, ["post_id"]),
        "fn": summarize_thread,
    },
    "suggest_tags": {
        "description": "제목/본문을 보고 기존 태그 위주로 태그를 추천한다.",
        "parameters": _schema({"title": {"type": "string"}, "body": {"type": "string"}}, ["title"]),
        "fn": suggest_tags,
    },
    "detect_duplicate": {
        "description": "제목/본문이 기존 게시글과 비슷한지(중복 가능성) 판단하고 유사 글을 돌려준다.",
        "parameters": _schema({"title": {"type": "string"}, "body": {"type": "string"}}, ["title"]),
        "fn": detect_duplicate,
    },
    "create_post_draft": {
        "description": "주제와 메모로 새 게시글 초안(제목/본문/태그)을 만든다. 저장은 하지 않는다.",
        "parameters": _schema({"topic": {"type": "string"}, "notes": {"type": "string"}}, ["topic"]),
        "fn": create_post_draft,
    },
    "ask_board": {
        "description": "게시판 글을 근거로 질문에 답한다(RAG). 답변과 참고 게시글(출처)을 돌려준다.",
        "parameters": _schema({"question": {"type": "string"}}, ["question"]),
        "fn": ask_board,
    },
}


def list_tools():
    """LLM/클라이언트에 보여줄 Tool 스키마 목록."""
    return [{"name": n, "description": t["description"], "parameters": t["parameters"]} for n, t in TOOLS.items()]


# ---------- 로그 ----------
def _summarize_result(resp):
    text = json.dumps(resp, ensure_ascii=False, default=str)
    return text if len(text) <= 200 else text[:200] + "…"


def _log(name, args, resp):
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        entry = {
            "time": datetime.now().isoformat(timespec="seconds"),
            "tool": name,
            "args": args if isinstance(args, dict) else repr(args),
            "success": bool(resp.get("ok")),
            "summary": _summarize_result(resp.get("result") if resp.get("ok") else resp.get("error")),
        }
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass  # 로그 실패가 Tool 결과를 막지 않게 한다


def call_tool(name, args=None):
    """Tool을 호출하고 표준 응답을 돌려준다. 예외는 밖으로 던지지 않는다."""
    args = {} if args is None else args
    try:
        if name not in TOOLS:
            raise ToolError(f"알 수 없는 Tool입니다: {name!r}. 사용 가능: {', '.join(TOOLS)}")
        if not isinstance(args, dict):
            raise ToolError("인자는 객체(dict)여야 합니다.")
        resp = {"ok": True, "result": TOOLS[name]["fn"](args)}
    except ToolError as e:
        resp = {"ok": False, "error": str(e)}
    except llm_client.LLMError as e:
        resp = {"ok": False, "error": f"AI 호출 실패: {e}"}
    except Exception as e:  # noqa: BLE001 - 예기치 못한 오류도 표준 형식으로
        resp = {"ok": False, "error": f"내부 오류: {type(e).__name__}: {e}"}
    _log(name, args, resp)
    return resp
