"""Day 3 검증: RAG 질의응답과 API (실제 Gemini 사용, 임시 서버 불필요 - Flask test client)."""
import app as app_module
import db
import rag

client = app_module.app.test_client()


def test_related_question_1():
    r = client.post("/api/rag/ask", json={"question": "프로세스와 스레드의 차이가 뭔가요?"}).get_json()
    print("[Q1]", r["answer"][:120].replace("\n", " "), [(s["post_id"], s["title"][:20], s["score"]) for s in r["sources"]])
    assert r["grounded"] and r["sources"]
    assert any("프로세스" in s["title"] for s in r["sources"])


def test_related_question_2():
    r = client.post("/api/rag/ask", json={"question": "문맥 교환 비용은 왜 생기고 어떻게 줄이나요?"}).get_json()
    print("[Q2]", r["answer"][:120].replace("\n", " "), [(s["post_id"], s["title"][:20], s["score"]) for s in r["sources"]])
    assert r["grounded"] and r["sources"]
    assert any("문맥 교환" in s["title"] for s in r["sources"])


def test_unrelated_question_is_insufficient():
    r = client.post("/api/rag/ask", json={"question": "파스타 맛있게 만드는 방법 알려줘"}).get_json()
    print("[Q3]", r)
    assert r["answer"] == rag.INSUFFICIENT and r["sources"] == [] and not r["grounded"]


def test_ask_validation():
    assert client.post("/api/rag/ask", json={"question": " "}).status_code == 400


def test_summarize():
    r = client.post("/api/posts/3/summarize")
    assert r.status_code == 200
    print("[요약]", r.get_json()["summary"][:150].replace("\n", " "))
    assert client.post("/api/posts/9999/summarize").status_code == 404


def test_auto_reindex_on_new_post_and_comment():
    res = client.post("/api/posts", json={"title": "자동 인덱싱 확인용 글", "body": "세마포어와 뮤텍스를 비교한 메모입니다.",
                                           "author": "tester", "tags": "테스트"})
    pid = res.get_json()["id"]
    with db.get_conn() as c:
        h1 = c.execute("SELECT doc_hash FROM rag_chunks WHERE post_id=?", (pid,)).fetchone()["doc_hash"]
    client.post(f"/api/posts/{pid}/comments", json={"author": "t2", "body": "댓글이 추가되면 문서 해시가 바뀌어야 합니다."})
    with db.get_conn() as c:
        h2 = c.execute("SELECT doc_hash FROM rag_chunks WHERE post_id=?", (pid,)).fetchone()["doc_hash"]
        n = c.execute("SELECT COUNT(*) FROM rag_chunks WHERE post_id=?", (pid,)).fetchone()[0]
    print(f"[재인덱싱] 새 글 {pid}: chunk {n}개, 해시 변경={h1 != h2}")
    assert h1 != h2 and n >= 1
    with db.get_conn() as c:  # 테스트 데이터 정리
        c.execute("DELETE FROM posts WHERE id=?", (pid,))


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn(); print("PASS", name)
    print("모든 Day 3 테스트 통과")
