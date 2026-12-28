"""SQLite storage for the archive."""
import sqlite3
import time
from pathlib import Path

from .settings import DB_PATH, MEDIA_DIR

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS chats(
  chat_key TEXT PRIMARY KEY,
  type TEXT DEFAULT '', title TEXT DEFAULT '', username TEXT DEFAULT '',
  member_count INTEGER DEFAULT 0, msg_count INTEGER DEFAULT 0, last_ts INTEGER DEFAULT 0,
  updated_at INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS idx_chats_last ON chats(last_ts DESC);

CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_key TEXT NOT NULL, msg_id INTEGER NOT NULL, date_ts INTEGER NOT NULL,
  sender_id TEXT, sender_name TEXT, is_from_me INTEGER DEFAULT 0,
  text TEXT DEFAULT '', media_kind TEXT, media_path TEXT,
  UNIQUE(chat_key, msg_id));
CREATE INDEX IF NOT EXISTS idx_msg_chat_date ON messages(chat_key, date_ts DESC);

CREATE TABLE IF NOT EXISTS links(url TEXT PRIMARY KEY, chat_key TEXT, date_ts INTEGER);

CREATE TABLE IF NOT EXISTS sessions(
  token TEXT PRIMARY KEY, kind TEXT, payload TEXT,
  expires_at INTEGER, used INTEGER DEFAULT 0);

CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(str(DB_PATH), timeout=15)
    con.row_factory = sqlite3.Row
    return con


def init_schema():
    with connect() as c:
        c.executescript(SCHEMA)


def upsert_chat(chat_key, type_=None, title=None, username=None, member_count=None):
    with connect() as c:
        c.execute("""INSERT INTO chats(chat_key,type,title,username,member_count)
                     VALUES(?,?,?,?,?)
                     ON CONFLICT(chat_key) DO UPDATE SET
                       type=COALESCE(NULLIF(excluded.type,''),chats.type),
                       title=COALESCE(NULLIF(excluded.title,''),chats.title),
                       username=COALESCE(NULLIF(excluded.username,''),chats.username),
                       member_count=MAX(chats.member_count,?)""",
                  (chat_key, type_ or "", title or "", username or "", int(member_count or 0)))


def bump_message(chat_key, ts):
    with connect() as c:
        c.execute("""UPDATE chats SET msg_count=msg_count+1,
                   last_ts=CASE WHEN last_ts > ? THEN last_ts ELSE ? END, updated_at=?
                   WHERE chat_key=?""", (ts, ts, int(time.time()), chat_key))


def count_messages(chat_key):
    with connect() as c:
        row = c.execute("SELECT COUNT(*) FROM messages WHERE chat_key=?", (chat_key,)).fetchone()
        return row[0] if row else 0


def max_ts(chat_key):
    with connect() as c:
        row = c.execute("SELECT MAX(date_ts) FROM messages WHERE chat_key=?", (chat_key,)).fetchone()
        return row[0] or 0


def get_media_path(chat_key, msg_id):
    with connect() as c:
        row = c.execute("SELECT media_path FROM messages WHERE chat_key=? AND msg_id=?",
                        (chat_key, msg_id)).fetchone()
        return (row[0] if row and row[0] else None)


def save_message_row(chat_key, msg_id, ts, sender_id, sender_name, is_from_me, text, kind, relpath):
    with connect() as c:
        cur = c.execute("""INSERT OR IGNORE INTO messages
            (chat_key,msg_id,date_ts,sender_id,sender_name,is_from_me,text,media_kind,media_path)
            VALUES(?,?,?,?,?,?,?,?,?)""",
            (chat_key, msg_id, ts, sender_id, sender_name or "", is_from_me, text or "", kind or "", relpath or ""))
        return cur.rowcount > 0


def set_media_path(chat_key, msg_id, path):
    with connect() as c:
        c.execute("UPDATE messages SET media_path=? WHERE chat_key=? AND msg_id=?", (path, chat_key, msg_id))


def add_links(urls, chat_key, ts):
    if not urls:
        return
    with connect() as c:
        for u in dict.fromkeys(urls):
            try:
                c.execute("INSERT OR IGNORE INTO links(url,chat_key,date_ts) VALUES(?,?,?)", (u, chat_key, ts))
            except sqlite3.OperationalError:
                pass


def resolve_chat(q):
    """Find a chat by key / numeric id / @username / title fragment."""
    q = (q or "").strip().lstrip("@")
    if not q:
        return None
    with connect() as c:
        exact = c.execute("SELECT chat_key,type,title,username,msg_count,last_ts FROM chats WHERE chat_key=?", (q,)).fetchone()
        if exact:
            return dict(exact)
        if q.isdigit():
            for cand in (f"c{q}", f"p{q}", "s0"):
                row = c.execute("""SELECT chat_key,type,title,username,msg_count,last_ts FROM chats WHERE chat_key=?""",
                                (cand,)).fetchone()
                if row:
                    return dict(row)
            row = c.execute("""SELECT chat_key,type,title,username,msg_count,last_ts FROM chats
                            WHERE username LIKE ? OR title LIKE ? LIMIT 5""", ("%" + q + "%", "%" + q + "%")).fetchall()
        else:
            row = c.execute("""SELECT chat_key,type,title,username,msg_count,last_ts FROM chats
                            WHERE username=? OR lower(title)=? OR username LIKE ? OR title LIKE ?
                            ORDER BY msg_count DESC LIMIT 1""", (q, q.lower(), "%" + q + "%", "%" + q + "%")).fetchone()
        return dict(row) if row else None


def list_chats(limit=50, q=None):
    sql = """SELECT chat_key,type,title,username,msg_count,last_ts FROM chats"""
    args: tuple = ()
    if q and q.strip():
        sql += " WHERE title LIKE ? OR username LIKE ? OR chat_key=?"
        like = "%" + q.strip() + "%"
        args = (like, like, q.strip())
    sql += " ORDER BY last_ts DESC LIMIT ?"
    with connect() as c:
        rows = c.execute(sql, tuple(args) + (limit,)).fetchall()
        return [dict(r) for r in rows]


def get_messages(chat_key, limit=100, before_id=None):
    sql = "SELECT id,msg_id,date_ts,sender_name,is_from_me,text,media_kind,media_path FROM messages WHERE chat_key=?"
    args = (chat_key,)
    if before_id:
        sql += " AND msg_id<?"
        args = args + (before_id,)
    sql += " ORDER BY date_ts DESC LIMIT ?"
    with connect() as c:
        rows = c.execute(sql, args + (limit,)).fetchall()
        return [dict(r) for r in rows]


def search_messages(q, chat_key=None, limit=30):
    like = "%" + q.strip() + "%" if q.strip() else None
    sql = """SELECT m.chat_key,m.msg_id,m.date_ts,m.is_from_me,m.media_kind,c.title,c.username,
              m.text FROM messages m JOIN chats c ON c.chat_key=m.chat_key WHERE 1=1"""
    args: list = []
    if chat_key:
        sql += " AND m.chat_key=?"
        args.append(chat_key)
    if like:
        sql += " AND (m.text LIKE ? OR c.title LIKE ?)"
        args.extend([like, like])
    sql += " ORDER BY m.date_ts DESC LIMIT ?"
    with connect() as c:
        rows = c.execute(sql, tuple(args) + (limit,)).fetchall()
        return [dict(r) for r in rows]


def stats():
    with connect() as c:
        out = {}
        out["messages"] = c.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        out["chats"] = c.execute("SELECT COUNT(*) FROM chats").fetchone()[0]
        out["media_msgs"] = c.execute("SELECT COUNT(*) FROM messages WHERE media_kind IS NOT NULL AND media_kind<>''").fetchone()[0]
        out["links"] = c.execute("SELECT COUNT(DISTINCT url) FROM links").fetchone()[0]
        row = c.execute("SELECT MIN(date_ts),MAX(date_ts) FROM messages").fetchone()
        out["oldest"], out["newest"] = (row[0], row[1]) if row and row[0] else (None, None)
        db_size = DB_PATH.stat().st_size if DB_PATH.exists() else 0
        media_size = sum(p.stat().st_size for p in MEDIA_DIR.rglob("*") if p.is_file()) if MEDIA_DIR.exists() else 0
        out["db_size"] = db_size
        out["media_size"] = media_size
        return out


def create_token(kind, payload="", ttl_sec=900):
    import secrets
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with connect() as c:
        c.execute("DELETE FROM sessions WHERE expires_at < ?", (now - 86400 * 3,))
        c.execute("INSERT INTO sessions(token,kind,payload,expires_at) VALUES(?,?,?,?)",
                  (token, kind, payload, now + ttl_sec))
    return token


def check_token(token, kind=None, consume=False):
    if not token:
        return None
    now = int(time.time())
    with connect() as c:
        row = c.execute("SELECT kind,payload,expires_at,used FROM sessions WHERE token=?", (token,)).fetchone()
        if not row or row["expires_at"] <= now:
            return None
        if kind and row["kind"] != kind:
            return None
        if consume:
            if row["used"]:
                return None
            c.execute("UPDATE sessions SET used=1 WHERE token=?", (token,))
        return {"token": token, "kind": row["kind"], "payload": row["payload"], "expires_at": row["expires_at"]}


def cleanup_stale_dir(base: Path, older_than_sec: int = 6 * 3600):
    if not base.exists():
        return
    cutoff = time.time() - older_than_sec
    for p in base.rglob("*"):
        if p.is_file() and p.stat().st_mtime < cutoff:
            try:
                p.unlink()
            except OSError:
                pass
