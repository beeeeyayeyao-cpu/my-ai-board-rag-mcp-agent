"""Day 2 검증: 실제 Gemini API와 board.db를 사용한다 (키 필요).

    python test_day2.py        # 요약 출력 포함
    pytest test_day2.py -s
"""
import db
import llm_client
import rag


def test_generate_text():
    out = llm_client.generate_text("'테스트 성공'이라고만 답해줘.")
    assert isinstance(out, str) and out
    print("[LLM 응답]", out[:60])


def test_empty_prompt_raises():
    try:
        llm_client.generate_text("  ")
    except llm_client.LLMError:
        return
    raise AssertionError("빈 프롬프트에서 LLMError가 발생해야 합니다.")


def test_chunking_overlap_and_size():
    text = ("문장입니다. " * 200).strip()
    chunks = rag.chunk_text(text, 450, 60)
    assert len(chunks) > 1
    assert all(len(c) <= 450 for c in chunks)
    # 인접 chunk 끝/시작이 겹쳐야 한다
    assert chunks[0][-20:] in chunks[1] or chunks[1][:20] in chunks[0]
    assert rag.chunk_text("짧은 글") == ["짧은 글"]


def test_index_all_and_stats():
    rag.init_rag_tables()
    n_posts = len(db.list_posts())
    assert n_posts >= 30, f"게시글 {n_posts}개: 30개 이상 필요"

    first = rag.index_all()
    s1 = rag.stats()
    print(f"[1차 인덱싱] {first} / chunk {s1['chunks']}개, 게시글 {s1['posts']}개, 차원 {s1['dims']}")
    assert s1["posts"] == n_posts, "모든 게시글에 chunk가 있어야 합니다."
    assert s1["chunks"] >= n_posts
    assert s1["dims"] == [llm_client.EMBED_DIM]

    second = rag.index_all()  # 중복 저장 방지: 모두 skipped
    s2 = rag.stats()
    print(f"[2차 인덱싱] {second} / chunk {s2['chunks']}개")
    assert second.get("indexed", 0) == 0
    assert s2["chunks"] == s1["chunks"]


def test_metadata_and_vectors():
    with db.get_conn() as conn:
        rows = conn.execute("SELECT * FROM rag_chunks ORDER BY post_id, chunk_index").fetchall()
    assert rows
    for r in rows:
        assert r["post_id"] and r["title"] and r["chunk_text"] and r["chunk_index"] >= 0
        assert len(rag.blob_to_vec(r["embedding"])) == r["dim"]
    sample = rows[0]
    print(f"[샘플] post_id={sample['post_id']} title={sample['title']!r} idx={sample['chunk_index']} dim={sample['dim']}")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)
    print("모든 Day 2 테스트 통과")
