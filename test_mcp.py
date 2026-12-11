"""Day 4 검증: 모든 Tool 정상 호출 + 잘못된 입력 오류 응답 + 로그 확인 (실제 Gemini 사용)."""
import json

import mcp_tools as m


def show(label, resp):
    print(f"[{label}]", json.dumps(resp, ensure_ascii=False)[:220])


def test_registry():
    names = {t["name"] for t in m.list_tools()}
    assert len(names) >= 4 and {"search_posts", "get_post", "summarize_thread", "suggest_tags", "detect_duplicate", "create_post_draft"} <= names
    assert all(t["description"] and t["parameters"]["type"] == "object" for t in m.list_tools())


def test_search_posts():
    r = m.call_tool("search_posts", {"keyword": "스레드"}); show("search keyword", r)
    assert r["ok"] and r["result"]["count"] >= 2
    r = m.call_tool("search_posts", {"tag": "알고리즘", "limit": 3}); show("search tag", r)
    assert r["ok"] and 1 <= r["result"]["count"] <= 3
    r = m.call_tool("search_posts", {"date_from": "2026-11-01", "date_to": "2026-11-05"}); show("search date", r)
    assert r["ok"] and r["result"]["count"] >= 1


def test_get_post():
    r = m.call_tool("get_post", {"post_id": 3}); show("get_post", r)
    assert r["ok"] and r["result"]["comments"] and "body" in r["result"]


def test_summarize_thread():
    r = m.call_tool("summarize_thread", {"post_id": 3}); show("summarize", r)
    assert r["ok"] and r["result"]["summary"]


def test_suggest_tags():
    r = m.call_tool("suggest_tags", {"title": "스레드와 프로세스 문맥 교환", "body": "컨텍스트 스위칭 비용과 캐시"}); show("suggest_tags", r)
    assert r["ok"] and 1 <= len(r["result"]["tags"]) <= 5


def test_detect_duplicate():
    r = m.call_tool("detect_duplicate", {"title": "프로세스와 스레드 차이가 뭔가요?", "body": "둘의 차이를 알고 싶어요"}); show("dup(유사)", r)
    assert r["ok"] and r["result"]["similar_posts"] and r["result"]["is_duplicate"]
    r = m.call_tool("detect_duplicate", {"title": "맛있는 파스타 레시피", "body": "토마토 소스 만드는 법"}); show("dup(무관)", r)
    assert r["ok"] and not r["result"]["is_duplicate"]


def test_create_post_draft():
    r = m.call_tool("create_post_draft", {"topic": "해시 테이블 충돌 해결", "notes": "체이닝과 개방 주소법"}); show("draft", r)
    assert r["ok"] and r["result"]["title"] and r["result"]["body"]


def test_invalid_inputs():
    cases = [
        ("get_post", {}),                                # 누락
        ("get_post", {"post_id": "3"}),                  # 타입 오류
        ("get_post", {"post_id": 99999}),                # 없는 ID
        ("get_post", {"post_id": 0}),                    # 범위
        ("search_posts", {}),                            # 조건 없음
        ("search_posts", {"date_from": "2026/11/01"}),   # 날짜 형식
        ("search_posts", {"keyword": "a", "limit": 500}),
        ("suggest_tags", {"title": "  "}),
        ("detect_duplicate", {"body": "제목 없음"}),
        ("summarize_thread", {"post_id": 99999}),
        ("no_such_tool", {}),
        ("get_post", "문자열 인자"),
    ]
    for name, args in cases:
        r = m.call_tool(name, args); show(f"오류 {name} {args!r}"[:60], r)
        assert r["ok"] is False and isinstance(r["error"], str) and r["error"]


def test_log_written():
    with open(m.LOG_PATH, encoding="utf-8") as f:
        lines = [json.loads(l) for l in f if l.strip()]
    assert lines and {"time", "tool", "args", "success", "summary"} <= set(lines[-1])
    assert any(l["success"] for l in lines) and any(not l["success"] for l in lines)
    print(f"[로그] {len(lines)}건, 마지막: {lines[-1]}")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn(); print("PASS", name)
    print("모든 Day 4 테스트 통과")
