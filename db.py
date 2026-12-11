"""SQLite 접근 계층. 테이블 생성과 게시글/댓글 CRUD를 담당한다."""
import json
import os
import sqlite3
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("BOARD_DB_PATH", os.path.join(BASE_DIR, "board.db"))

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

CREATE INDEX IF NOT EXISTS idx_posts_created_at ON posts(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_comments_post_id ON comments(post_id);
"""


def now_iso():
    return datetime.now().isoformat(timespec="seconds")


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with get_conn() as conn:
        conn.executescript(SCHEMA)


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


def list_posts():
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, title, author, tags, created_at FROM posts "
            "ORDER BY created_at DESC, id DESC"
        ).fetchall()
    return [_post_row(r) for r in rows]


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


def create_post(title, body, author, tags, created_at=None, conn=None):
    sql = "INSERT INTO posts (title, body, author, tags, created_at) VALUES (?, ?, ?, ?, ?)"
    params = (title, body, author, json.dumps(tags, ensure_ascii=False), created_at or now_iso())
    if conn is not None:
        return conn.execute(sql, params).lastrowid
    with get_conn() as c:
        return c.execute(sql, params).lastrowid


def create_comment(post_id, author, body, created_at=None, conn=None):
    sql = "INSERT INTO comments (post_id, author, body, created_at) VALUES (?, ?, ?, ?)"
    params = (post_id, author, body, created_at or now_iso())
    if conn is not None:
        return conn.execute(sql, params).lastrowid
    with get_conn() as c:
        return c.execute(sql, params).lastrowid


def get_comment(comment_id):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, post_id, author, body, created_at FROM comments WHERE id = ?",
            (comment_id,),
        ).fetchone()
    return dict(row) if row else None


def post_exists(post_id):
    with get_conn() as conn:
        return conn.execute("SELECT 1 FROM posts WHERE id = ?", (post_id,)).fetchone() is not None
