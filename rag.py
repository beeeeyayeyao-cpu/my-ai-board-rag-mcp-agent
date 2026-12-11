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


def init_rag_tables():
    db.init_db()
    with db.get_conn() as conn:
        conn.executescript(RAG_SCHEMA)


# ---------- 문서 변환 / chunking ----------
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
def vec_to_blob(vec):
    return np.asarray(vec, dtype=np.float32).tobytes()


def blob_to_vec(blob):
    return np.frombuffer(blob, dtype=np.float32)


# ---------- 인덱싱 ----------
def _doc_hash(doc):
    return hashlib.sha256(doc.encode("utf-8")).hexdigest()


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
