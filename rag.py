"""RAG: 게시글 → 문서 텍스트 → chunk → 임베딩 → SQLite(rag_chunks) 저장.

Day 3에서 검색/답변 함수를 이 모듈에 이어서 추가한다.
"""
import hashlib
import json
import sqlite3

import numpy as np

import db
import llm_client

CHUNK_SIZE = 450
CHUNK_OVERLAP = 60

RAG_SCHEMA = """
CREATE TABLE IF NOT EXISTS rag_chunks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id      INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    title        TEXT NOT NULL,
    chunk_index  INTEGER NOT NULL,
    chunk_text   TEXT NOT NULL,
    embedding    BLOB NOT NULL,          -- float32 배열 바이트
    dim          INTEGER NOT NULL,
    doc_hash     TEXT NOT NULL,          -- 게시글 문서 내용의 해시 (변경 감지용)
    UNIQUE (post_id, chunk_index)
);
CREATE INDEX IF NOT EXISTS idx_rag_chunks_post ON rag_chunks(post_id);
"""

#rag_chunks 테이블을 만듭니다(UNIQUE(post_id, chunk_index), 글 삭제 시 CASCADE).
def init_rag_tables():
    db.init_db()
    with db.get_conn() as conn:
        conn.executescript(RAG_SCHEMA)


# ---------- 문서 변환 / chunking ----------
#제목, 작성자, 태그, 본문, [댓글] 목록을 한 문자열로 합칩니다. 
#이 문자열이 검색 대상 문서입니다.
def post_to_document(post):
    """게시글(dict, get_post 결과)을 RAG용 텍스트 한 덩어리로 만든다."""
    tags = ", ".join(post.get("tags") or [])
    lines = [
        f"제목: {post['title']}",
        f"작성자: {post['author']}",
        f"태그: {tags}" if tags else "태그: 없음",
        "",
        post["body"].strip(),
    ]
    comments = post.get("comments") or []
    if comments:
        lines += ["", "[댓글]"]
        lines += [f"- {c['author']}: {c['body'].strip()}" for c in comments]
    return "\n".join(lines)

#450자 이하면 통째로 반환합니다. 길면 450자 창을 잡되, 뒤쪽 절반 구간에서 줄바꿈/공백을 찾아 거기서 끊고, 
#다음 시작을 끝-60으로 잡아 겹칩니다. max(end-overlap, start+1)로 무한 루프를 막습니다.
def chunk_text(text, chunk_size=CHUNK_SIZE, overlap=CHUNK_OVERLAP):
    """text를 chunk_size 글자 단위로 자르되 overlap만큼 겹친다.
    가능하면 줄바꿈/공백 경계에서 끊어 단어 중간 절단을 줄인다."""
    if overlap >= chunk_size:
        raise ValueError("overlap은 chunk_size보다 작아야 합니다.")
    text = text.strip()
    if len(text) <= chunk_size:
        return [text] if text else []
    chunks, start = [], 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        if end < len(text):
            window_start = start + chunk_size // 2
            cut = max(text.rfind("\n", window_start, end), text.rfind(" ", window_start, end))
            if cut > start:
                end = cut
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return chunks


# ---------- 임베딩 직렬화 ----------
#float32 numpy 배열 -> 바이트.
def vec_to_blob(vec):
    return np.asarray(vec, dtype=np.float32).tobytes()

#바이트 -> float32 numpy 배열.
def blob_to_vec(blob):
    return np.frombuffer(blob, dtype=np.float32)


# ---------- 인덱싱 ----------
#문서의 SHA-256.
def _doc_hash(doc):
    return hashlib.sha256(doc.encode("utf-8")).hexdigest()

#글이 없으면 chunk를 삭제하고 missing을 반환합니다. 문서 해시가 저장된 값과 같으면 skipped입니다.
#아니면 chunk를 만들고 "제목\n본문chunk" 를 임베딩한 뒤 기존 chunk를 지우고 새로 넣습니다. 
#임베딩이 성공한 뒤에만 교체하므로 실패해도 이전 상태가 유지됩니다.
def index_post(post_id, force=False):
    """게시글 하나를 (재)인덱싱한다. 내용이 그대로면 임베딩 호출 없이 건너뛴다.
    반환: 'skipped' | 'indexed' | 'missing'"""
    post = db.get_post(post_id)
    if post is None:
        with db.get_conn() as conn:
            conn.execute("DELETE FROM rag_chunks WHERE post_id = ?", (post_id,))
        return "missing"

    doc = post_to_document(post)
    h = _doc_hash(doc)
    with db.get_conn() as conn:
        row = conn.execute("SELECT doc_hash FROM rag_chunks WHERE post_id = ? LIMIT 1", (post_id,)).fetchone()
    if row and row["doc_hash"] == h and not force:
        return "skipped"

    chunks = chunk_text(doc)
    # 제목을 앞에 붙여 임베딩하면 chunk가 본문 중간이어도 주제를 잃지 않는다.
    vectors = llm_client.get_embeddings([f"{post['title']}\n{c}" for c in chunks])

    with db.get_conn() as conn:  # 임베딩 성공 후에만 기존 chunk를 교체 (실패 시 이전 상태 유지)
        conn.execute("DELETE FROM rag_chunks WHERE post_id = ?", (post_id,))
        conn.executemany(
            "INSERT INTO rag_chunks (post_id, title, chunk_index, chunk_text, embedding, dim, doc_hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(post_id, post["title"], i, c, vec_to_blob(v), len(v), h)
             for i, (c, v) in enumerate(zip(chunks, vectors))],
        )
    return "indexed"

#전체 인덱싱과 현황 집계(python rag.py가 이 둘을 실행합니다).
def index_all(force=False):
    """모든 게시글을 인덱싱한다. 반환: {'indexed': n, 'skipped': n}"""
    init_rag_tables()
    result = {"indexed": 0, "skipped": 0}
    for p in db.list_posts():
        status = index_post(p["id"], force=force)
        result[status] = result.get(status, 0) + 1
    return result


def stats():
    with db.get_conn() as conn:
        n_chunks = conn.execute("SELECT COUNT(*) FROM rag_chunks").fetchone()[0]
        n_posts = conn.execute("SELECT COUNT(DISTINCT post_id) FROM rag_chunks").fetchone()[0]
        dims = [r[0] for r in conn.execute("SELECT DISTINCT dim FROM rag_chunks")]
    return {"chunks": n_chunks, "posts": n_posts, "dims": dims}


if __name__ == "__main__":
    init_rag_tables()
    print("인덱싱:", index_all())
    print("현황:", stats())


# ---------- 검색 (Day 3) ----------
TOP_K = 4
MIN_SCORE = 0.72   # 코사인 유사도 임계치 (관련 질문 0.76+, 무관 질문 0.67 이하로 실측)
SECONDARY_MIN = 0.62  # 최고 점수가 임계치를 넘을 때 함께 포함할 최소 점수
INSUFFICIENT = "관련 게시글 근거가 부족합니다."

#모든 chunk 행을 읽습니다.
def _load_chunks():
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT post_id, title, chunk_index, chunk_text, embedding FROM rag_chunks"
        ).fetchall()
    return rows

#질문 임베딩을 정규화하고, chunk 행렬도 행별로 정규화한 뒤 행렬곱(mat @ q)으로 코사인 유사도를 한 번에 계산합니다. 
#글별 최고 chunk만 남기고 상위 4개를 고릅니다. 최고 점수가 0.72 미만이면 빈 목록이고, 통과하면 0.62 이상인 글만 반환합니다.
def search(question, k=TOP_K, min_score=MIN_SCORE):
    """질문과 가장 유사한 chunk를 코사인 유사도로 찾는다.
    같은 게시글의 chunk는 점수가 가장 높은 하나만 남긴다.
    반환: [{post_id, title, chunk_index, chunk_text, score}, ...] (점수 내림차순)"""
    rows = _load_chunks()
    if not rows:
        return []
    q = np.asarray(llm_client.get_embedding(question, task_type="RETRIEVAL_QUERY"), dtype=np.float32)
    q /= (np.linalg.norm(q) or 1.0)
    mat = np.vstack([blob_to_vec(r["embedding"]) for r in rows])
    mat = mat / np.clip(np.linalg.norm(mat, axis=1, keepdims=True), 1e-12, None)
    scores = mat @ q

    best = {}
    for r, s in zip(rows, scores):
        if r["post_id"] not in best or s > best[r["post_id"]]["score"]:
            best[r["post_id"]] = {
                "post_id": r["post_id"], "title": r["title"], "chunk_index": r["chunk_index"],
                "chunk_text": r["chunk_text"], "score": float(s),
            }
    hits = sorted(best.values(), key=lambda h: h["score"], reverse=True)[:k]
    # 최고 점수가 임계치를 못 넘으면 근거 없음. 넘으면 보조 하한(SECONDARY_MIN) 이상인 글도 함께 쓴다.
    if not hits or hits[0]["score"] < min_score:
        return []
    return [h for h in hits if h["score"] >= SECONDARY_MIN]


# ---------- 질의응답 / 요약 (Day 3) ----------
ANSWER_SYSTEM = (
    "너는 개발 학습 게시판의 도우미다. 반드시 제공된 [참고 게시글]에 있는 내용만 근거로 한국어로 간결하게 답한다. "
    "질문의 일부만 근거가 있으면 근거가 있는 부분만 답하고, 근거가 없는 부분은 '게시글에서 확인되지 않음'이라고 짧게 덧붙인다. "
    "질문과 관련된 내용이 참고 게시글에 전혀 없을 때에만 정확히 '" + INSUFFICIENT + "' 라고만 답한다. "
    "추측하거나 게시글에 없는 사실을 지어내지 않는다."
)

#검색 결과가 없으면 LLM을 부르지 않고 "근거 부족"을 반환합니다. 
#있으면 [참고 게시글 #id · 제목] 형식의 Context와 질문을 프롬프트로 만들어 생성합니다. 
#답에 "근거 부족" 문구가 있으면 grounded=False로 하고 출처를 비웁니다.
def ask(question, k=TOP_K, min_score=MIN_SCORE):
    """RAG 질의응답. 반환: {answer, sources:[{post_id,title,score}], grounded}"""
    hits = search(question, k=k, min_score=min_score)
    if not hits:
        return {"answer": INSUFFICIENT, "sources": [], "grounded": False}

    context = "\n\n".join(
        f"[참고 게시글 #{h['post_id']} · {h['title']}]\n{h['chunk_text']}" for h in hits
    )
    prompt = f"{context}\n\n[질문]\n{question}\n\n위 참고 게시글만 근거로 답하라."
    answer = llm_client.generate_text(prompt, system=ANSWER_SYSTEM)
    grounded = INSUFFICIENT not in answer
    sources = [{"post_id": h["post_id"], "title": h["title"], "score": round(h["score"], 3)} for h in hits]
    return {"answer": answer, "sources": sources if grounded else [], "grounded": grounded}

#문서를 만들어 "핵심 요약 + 댓글 요약" 형식으로 요약시킵니다.
def summarize_post(post_id):
    """게시글 본문과 댓글을 요약한다. 글이 없으면 None."""
    post = db.get_post(post_id)
    if post is None:
        return None
    doc = post_to_document(post)
    prompt = (
        "다음 게시글과 댓글을 한국어로 요약하라.\n"
        "형식: 1) 핵심 요약 2~3문장 2) 댓글 요약(댓글이 없으면 '댓글 없음').\n\n" + doc
    )
    return llm_client.generate_text(prompt, system="너는 게시글 요약 도우미다. 원문에 없는 내용은 추가하지 않는다.")
