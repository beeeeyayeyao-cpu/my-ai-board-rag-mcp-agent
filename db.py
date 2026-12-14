"""SQLite 접근 계층. 테이블 생성과 게시글/댓글 CRUD를 담당한다."""
import json
import os
import sqlite3
from datetime import datetime

#DB 파일이 어디에 있는지 경로를 정하는 코드

#db.py가 있는 프로젝트 폴더가 BASE_DIR입니다.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
#파일 경로를 환경변수 BOARD_DB_PATH에서 가져오고, 없으면 BASE_DIR/board.db를 씁니다.
DB_PATH = os.environ.get("BOARD_DB_PATH", os.path.join(BASE_DIR, "board.db"))

#게시판이 쓰는 SQLite 테이블 2개와 인덱스 2개를 만드는 SQL(게시글, 댓글)
SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    body        TEXT NOT NULL,
    author      TEXT NOT NULL,
    tags        TEXT NOT NULL DEFAULT '[]',   -- JSON 배열 문자열
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS comments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id     INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    author      TEXT NOT NULL,
    body        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

#글을 최신순으로 정렬해 목록을 보여줄 때 빠르게 합니다.
CREATE INDEX IF NOT EXISTS idx_posts_created_at ON posts(created_at DESC);
#특정 글의 댓글을 찾을 때 빠르게 합니다.
CREATE INDEX IF NOT EXISTS idx_comments_post_id ON comments(post_id);
"""


#현재 시각을 예)2026-12-14T10:30:00 형식 문자열로 만듭니다.
def now_iso():
    return datetime.now().isoformat(timespec="seconds")

#DB 연결을 엽니다. row_factory=Row로 컬럼을 이름으로 읽게 하고, foreign_keys=ON을 켭니다. 
#SQLite는 이걸 켜야 외래 키와 CASCADE가 동작합니다.
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

#SCHEMA를 실행해 posts, comments 테이블과 인덱스를 만듭니다.
#IF NOT EXISTS라 여러 번 호출해도 안전합니다.
def init_db():
    with get_conn() as conn:
        conn.executescript(SCHEMA)

#DB 행을 dict로 바꿉니다. tags는 JSON 문자열이라 json.loads로 리스트로 복원하고,
#목록에서는 본문을 빼서 가볍게 합니다.
def _post_row(row, include_body=False):
    post = {
        "id": row["id"],
        "title": row["title"],
        "author": row["author"],
        "tags": json.loads(row["tags"] or "[]"),
        "created_at": row["created_at"],
    }
    if include_body:
        post["body"] = row["body"]
    return post

#글 목록(본문 제외)을 최신순으로 반환합니다.
def list_posts():
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, title, author, tags, created_at FROM posts "
            "ORDER BY created_at DESC, id DESC"
        ).fetchall()
    return [_post_row(r) for r in rows]

#글 1개와 그 댓글(오래된 순)을 합쳐 반환합니다. 없으면 None입니다.
def get_post(post_id):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
        if row is None:
            return None
        comments = conn.execute(
            "SELECT id, post_id, author, body, created_at FROM comments "
            "WHERE post_id = ? ORDER BY created_at ASC, id ASC",
            (post_id,),
        ).fetchall()
    post = _post_row(row, include_body=True)
    post["comments"] = [dict(c) for c in comments]
    return post

#글을 INSERT하고 새 id를 반환합니다. 태그는 json.dumps로 저장합니다. 
#conn 인자는 seed가 한 트랜잭션으로 묶어 넣을 때 씁니다.
def create_post(title, body, author, tags, created_at=None, conn=None):
    sql = "INSERT INTO posts (title, body, author, tags, created_at) VALUES (?, ?, ?, ?, ?)"
    params = (title, body, author, json.dumps(tags, ensure_ascii=False), created_at or now_iso())
    if conn is not None:
        return conn.execute(sql, params).lastrowid
    with get_conn() as c:
        return c.execute(sql, params).lastrowid

#댓글 저장
def create_comment(post_id, author, body, created_at=None, conn=None):
    sql = "INSERT INTO comments (post_id, author, body, created_at) VALUES (?, ?, ?, ?)"
    params = (post_id, author, body, created_at or now_iso())
    if conn is not None:
        return conn.execute(sql, params).lastrowid
    with get_conn() as c:
        return c.execute(sql, params).lastrowid

#댓글 단건 조회
def get_comment(comment_id):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, post_id, author, body, created_at FROM comments WHERE id = ?",
            (comment_id,),
        ).fetchone()
    return dict(row) if row else None

#SELECT 1로 글 존재 여부만 확인합니다. 댓글 저장 전에 404 판단에 씁니다.
def post_exists(post_id):
    with get_conn() as conn:
        return conn.execute("SELECT 1 FROM posts WHERE id = ?", (post_id,)).fetchone() is not None
