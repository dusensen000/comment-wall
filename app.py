"""Single-process collaborative wall. SQLite is authoritative for all persisted board state."""
import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager, contextmanager, suppress
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints, field_validator

from minimax_sentiment import MODEL, REVISION, ClassificationError, api_key, classify_with_model
from sentiment import classify as estimate
from wall_agent import (
    AGENT_NAME,
    _fallback_weather,
    ensure_agent_user,
    generate_reply,
    generate_weather,
    is_mentioned,
    pick_spot,
)

logger = logging.getLogger("comment_wall")

ROOT = Path(__file__).resolve().parent
DATABASE = Path(os.getenv("WALL_DB", ROOT / "data" / "wall.sqlite3"))
TTL = 7 * 86400
LIVE_POSITION_TTL = 10.0
LIVE_DRAFT_TTL = 45.0
AUTH_RATE_WINDOW = 60.0
AUTH_RATE_LIMIT = 30
AGENT_RATE_LIMIT = 10
CONSOLATION_COOLDOWN = 60.0
WEATHER_COOLDOWN = 8.0

# One entry per EventSource connection. Multiple tabs count as one person.
listeners: dict[asyncio.Event, tuple[int, str]] = {}
# Ephemeral in-flight drag coordinates (note_id -> (x, y, owner_id, monotonic_ts)) to avoid SQLite write amplification.
live_positions: dict[int, tuple[float, float, int, float]] = {}
# Ephemeral active new-note drafts (user_id -> (name, x, y, color, monotonic_ts)).
live_drafts: dict[int, tuple[str, float, float, int, float]] = {}
# Cached shared board data invalidated on persisted writes so N listeners do not trigger N full-table scans.
_board_cache: dict | None = None
# In-memory sliding-window buckets for rate limiting: (client_ip, action) -> deque[monotonic_ts].
_auth_attempts: dict[tuple[str, str], deque[float]] = defaultdict(deque)


@contextmanager
def database():
    db = sqlite3.connect(DATABASE, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        with db:
            yield db
    finally:
        db.close()


def invalidate_board():
    global _board_cache
    _board_cache = None


def reset_runtime_state():
    """Clear in-memory caches and rate-limit state (used on startup and in tests)."""
    listeners.clear()
    live_positions.clear()
    live_drafts.clear()
    _auth_attempts.clear()
    invalidate_board()


def _init_schema(db) -> int:
    db.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        salt BLOB NOT NULL, digest BLOB NOT NULL, is_bot INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS sessions(
        token TEXT PRIMARY KEY, user INTEGER NOT NULL REFERENCES users, expires INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS notes(
        id INTEGER PRIMARY KEY, owner INTEGER NOT NULL REFERENCES users, body TEXT NOT NULL,
        x REAL NOT NULL, y REAL NOT NULL, color INTEGER NOT NULL,
        created INTEGER NOT NULL, updated INTEGER NOT NULL, version INTEGER NOT NULL DEFAULT 1,
        kind TEXT NOT NULL DEFAULT 'note', reply_to INTEGER);
    CREATE TABLE IF NOT EXISTS likes(
        note INTEGER NOT NULL REFERENCES notes, user INTEGER NOT NULL REFERENCES users,
        PRIMARY KEY(note,user));
    CREATE TABLE IF NOT EXISTS wall_layout(
        id INTEGER PRIMARY KEY CHECK(id=1), grouped INTEGER NOT NULL DEFAULT 0);
    INSERT OR IGNORE INTO wall_layout(id) VALUES(1);
    CREATE TABLE IF NOT EXISTS wall_weather(
        id INTEGER PRIMARY KEY CHECK(id=1),
        weather TEXT NOT NULL DEFAULT 'partly_cloudy',
        mood_index INTEGER NOT NULL DEFAULT 75,
        headline TEXT NOT NULL DEFAULT '',
        bulletin TEXT NOT NULL DEFAULT '',
        hot_tags TEXT NOT NULL DEFAULT '[]',
        updated INTEGER NOT NULL DEFAULT 0,
        note_count INTEGER NOT NULL DEFAULT -1,
        engine TEXT NOT NULL DEFAULT '');
    INSERT OR IGNORE INTO wall_weather(id) VALUES(1);
    CREATE TABLE IF NOT EXISTS note_sequence(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), last_id INTEGER NOT NULL);
    INSERT OR IGNORE INTO note_sequence SELECT 1, COALESCE(MAX(id),0) FROM notes;
    """)

    user_cols = {row["name"] for row in db.execute("PRAGMA table_info(users)")}
    if "is_bot" not in user_cols:
        db.execute("ALTER TABLE users ADD COLUMN is_bot INTEGER NOT NULL DEFAULT 0")

    columns = {row["name"] for row in db.execute("PRAGMA table_info(notes)")}
    if "sentiment" not in columns:
        db.execute("ALTER TABLE notes ADD COLUMN sentiment TEXT NOT NULL DEFAULT 'neutral'")
        rows = db.execute("SELECT id, body FROM notes").fetchall()
        db.executemany("UPDATE notes SET sentiment=? WHERE id=?",
                       ((estimate(row["body"]), row["id"]) for row in rows))
    for name, definition in (
        ("classifier", "TEXT NOT NULL DEFAULT ''"),
        ("attempts", "INTEGER NOT NULL DEFAULT 0"),
        ("retry_after", "INTEGER NOT NULL DEFAULT 0"),
        ("kind", "TEXT NOT NULL DEFAULT 'note'"),
        ("reply_to", "INTEGER"),
    ):
        if name not in columns:
            db.execute(f"ALTER TABLE notes ADD COLUMN {name} {definition}")

    # After restart, allow another attempt for human notes that exhausted their retries.
    db.execute("UPDATE notes SET attempts=0,retry_after=0 WHERE classifier<>? AND attempts>=3", (REVISION,))
    agent_id = ensure_agent_user(db)

    weather_row = db.execute("SELECT note_count FROM wall_weather WHERE id=1").fetchone()
    if weather_row and weather_row["note_count"] == -1:
        human_notes = [
            dict(r)
            for r in db.execute("""SELECT n.*, u.name, COUNT(l.user) AS likes
                FROM notes n JOIN users u ON u.id=n.owner LEFT JOIN likes l ON l.note=n.id
                WHERE n.kind='note' GROUP BY n.id ORDER BY n.id""")
        ]
        seed = _fallback_weather(human_notes)
        db.execute(
            """UPDATE wall_weather SET weather=?, mood_index=?, headline=?, bulletin=?,
               hot_tags=?, updated=?, note_count=?, engine=? WHERE id=1""",
            (
                seed["weather"],
                seed["mood_index"],
                seed["headline"],
                seed["bulletin"],
                json.dumps(seed["hot_tags"], ensure_ascii=False),
                int(time.time()),
                len(human_notes),
                seed["engine"],
            ),
        )
    return agent_id


@asynccontextmanager
async def lifespan(app):
    app.state.jobs = asyncio.Event()
    app.state.agent_queue = asyncio.Queue()
    app.state.agent_status = ""
    app.state.last_consolation_at = 0.0
    app.state.last_weather_at = 0.0
    reset_runtime_state()
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    with database() as db:
        app.state.agent_id = _init_schema(db)

    clf_worker = asyncio.create_task(classification_worker()) if api_key() else None
    bot_worker = asyncio.create_task(agent_worker())
    try:
        yield
    finally:
        for task in (clf_worker, bot_worker):
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def wake():
    for event in list(listeners):
        event.set()


def enqueue_agent_job(job: dict):
    queue = getattr(app.state, "agent_queue", None)
    if queue is not None:
        queue.put_nowait(job)


async def classification_worker():
    # Durable queue: each unfinished note retains its version and retry state in SQLite.
    jobs = app.state.jobs
    while True:
        jobs.clear()
        with database() as db:
            note = db.execute("""SELECT id,version,body,attempts FROM notes
                WHERE kind='note' AND classifier<>? AND attempts<3 AND retry_after<=?
                ORDER BY attempts,id LIMIT 1""", (REVISION, int(time.time()))).fetchone()
        if note is None:
            try:
                await asyncio.wait_for(jobs.wait(), 10)
            except asyncio.TimeoutError:
                pass
            continue
        key = (note["id"], note["version"])
        try:
            label = await asyncio.to_thread(classify_with_model, note["body"])
        except ClassificationError as error:
            attempt = note["attempts"] + 1
            logger.warning("Classification failed for note %d (attempt %d): %s", note["id"], attempt, error)
            with database() as db:
                db.execute("""UPDATE notes SET attempts=?,retry_after=? WHERE id=? AND version=?""",
                           (attempt, int(time.time()) + 30 * attempt, *key))
            invalidate_board()
            wake()
            await asyncio.sleep(2)
        else:
            with database() as db:
                updated = db.execute("""UPDATE notes SET sentiment=?,classifier=?,attempts=0,retry_after=0
                    WHERE id=? AND version=?""", (label, REVISION, *key)).rowcount
            if updated:
                invalidate_board()
                wake()


async def agent_worker():
    """Background worker executing @鹰小言 replies, empathy notes, and weather updates."""
    queue: asyncio.Queue = app.state.agent_queue
    while True:
        job = await queue.get()
        kind = job.get("type")
        try:
            if kind == "reply":
                app.state.agent_status = "鹰小言正在思考回复…"
                wake()
                with database() as db:
                    all_notes = [dict(r) for r in db.execute("SELECT id,x,y,kind FROM notes ORDER BY id")]
                    human_notes = [
                        dict(r)
                        for r in db.execute("""SELECT n.*, u.name, COUNT(l.user) AS likes
                            FROM notes n JOIN users u ON u.id=n.owner LEFT JOIN likes l ON l.note=n.id
                            WHERE n.kind='note' GROUP BY n.id ORDER BY n.id""")
                    ]
                    anchor_id = job.get("anchor_id")
                    anchor = next((n for n in all_notes if n["id"] == anchor_id), None) if anchor_id else None
                reply_text, sentiment = await asyncio.to_thread(
                    generate_reply,
                    job.get("question", ""),
                    human_notes,
                    job.get("author_name", "同事"),
                    is_consolation=bool(job.get("is_consolation")),
                )
                now = int(time.time())
                px, py = pick_spot(all_notes, anchor)
                with database() as db:
                    note_id = db.execute("""UPDATE note_sequence SET last_id=MAX(last_id,
                        (SELECT COALESCE(MAX(id),0) FROM notes))+1 WHERE singleton=1 RETURNING last_id""").fetchone()[0]
                    db.execute(
                        """INSERT INTO notes(id,owner,body,x,y,color,created,updated,sentiment,classifier,kind,reply_to)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            note_id,
                            app.state.agent_id,
                            reply_text,
                            px,
                            py,
                            4,
                            now,
                            now,
                            sentiment,
                            REVISION if api_key() else "local-agent",
                            "agent",
                            anchor_id,
                        ),
                    )
                invalidate_board()
            elif kind == "weather":
                app.state.agent_status = "正在更新今日情绪气象台…"
                wake()
                with database() as db:
                    human_notes = [
                        dict(r)
                        for r in db.execute("""SELECT n.*, u.name, COUNT(l.user) AS likes
                            FROM notes n JOIN users u ON u.id=n.owner LEFT JOIN likes l ON l.note=n.id
                            WHERE n.kind='note' GROUP BY n.id ORDER BY n.id""")
                    ]
                report = await asyncio.to_thread(generate_weather, human_notes)
                now = int(time.time())
                with database() as db:
                    db.execute(
                        """UPDATE wall_weather SET weather=?, mood_index=?, headline=?, bulletin=?,
                           hot_tags=?, updated=?, note_count=?, engine=? WHERE id=1""",
                        (
                            report["weather"],
                            report["mood_index"],
                            report["headline"],
                            report["bulletin"],
                            json.dumps(report["hot_tags"], ensure_ascii=False),
                            now,
                            len(human_notes),
                            report["engine"],
                        ),
                    )
                invalidate_board()
        except Exception as error:
            logger.exception("Agent worker error on %s: %s", kind, error)
        finally:
            app.state.agent_status = ""
            wake()
            queue.task_done()


def token_hash(request: Request) -> str:
    return hashlib.sha256(request.cookies.get("wall_session", "").encode()).hexdigest()


def identity(db, request: Request) -> dict:
    row = db.execute("""SELECT u.id,u.name FROM users u JOIN sessions s ON s.user=u.id
        WHERE s.token=? AND s.expires>? AND u.is_bot=0""", (token_hash(request), time.time())).fetchone()
    if row is None:
        raise HTTPException(401, "请先登录")
    return dict(row)


def check_rate_limit(request: Request, action: str, limit: int | None = None):
    if os.getenv("DISABLE_RATE_LIMIT") == "1":
        return
    if limit is None:
        limit = AUTH_RATE_LIMIT
    client_ip = request.client.host if request.client else "unknown"
    now = time.monotonic()
    bucket = _auth_attempts[(client_ip, action)]
    cutoff = now - AUTH_RATE_WINDOW
    while bucket and bucket[0] <= cutoff:
        bucket.popleft()
    if len(bucket) >= limit:
        raise HTTPException(429, "操作过于频繁，请稍后再试")
    bucket.append(now)


class Account(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
    password: str = Field(min_length=6, max_length=128)

    @field_validator("name")
    @classmethod
    def single_line_name(cls, value: str) -> str:
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError("用户名不能包含控制字符或换行")
        return value


def password_hash(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)


def session(db, user: int, response: Response):
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode()).hexdigest()
    db.execute("DELETE FROM sessions WHERE expires<=?", (time.time(),))
    db.execute("INSERT INTO sessions VALUES(?,?,?)", (digest, user, int(time.time()) + TTL))
    response.set_cookie("wall_session", token, max_age=TTL, httponly=True, samesite="strict",
                        secure=os.getenv("COOKIE_SECURE") == "1")


@app.get("/healthz")
def healthz():
    with database() as db:
        db.execute("SELECT 1").fetchone()
    return {"ok": True, "engine": MODEL if api_key() else None, "agent": AGENT_NAME}


@app.post("/api/register")
def register(account: Account, request: Request, response: Response):
    check_rate_limit(request, "register")
    if account.name == AGENT_NAME:
        raise HTTPException(409, "这个用户名已被使用")
    salt = secrets.token_bytes(16)
    with database() as db:
        try:
            cur = db.execute("INSERT INTO users(name,salt,digest) VALUES(?,?,?)",
                             (account.name, salt, password_hash(account.password, salt)))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "这个用户名已被使用")
        session(db, cur.lastrowid, response)
        return {"id": cur.lastrowid, "name": account.name}


@app.post("/api/login")
def login(account: Account, request: Request, response: Response):
    check_rate_limit(request, "login")
    with database() as db:
        row = db.execute("SELECT * FROM users WHERE name=? AND is_bot=0", (account.name,)).fetchone()
        if row is None or not hmac.compare_digest(row["digest"], password_hash(account.password, row["salt"])):
            raise HTTPException(401, "用户名或密码错误")
        session(db, row["id"], response)
        return {"id": row["id"], "name": row["name"]}


@app.post("/api/logout")
async def logout(request: Request, response: Response):
    with database() as db:
        db.execute("DELETE FROM sessions WHERE token=?", (token_hash(request),))
    response.delete_cookie("wall_session")
    wake()
    return {"ok": True}


@app.get("/api/me")
def me(request: Request):
    with database() as db:
        return identity(db, request)


class Position(BaseModel):
    x: float = Field(ge=18, le=1430)
    y: float = Field(ge=24, le=628)


class MovePosition(Position):
    final: bool = True


Body = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class NewNote(Position):
    body: Body
    color: int = Field(default=0, ge=0, le=5)


class Edit(BaseModel):
    body: Body
    version: int


class Like(BaseModel):
    liked: bool


class SummonRequest(BaseModel):
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class DraftState(BaseModel):
    active: bool
    x: float = Field(default=200.0, ge=18, le=1430)
    y: float = Field(default=200.0, ge=24, le=628)
    color: int = Field(default=0, ge=0, le=5)


def owner_check(db, note: int, user: int):
    row = db.execute("SELECT owner FROM notes WHERE id=?", (note,)).fetchone()
    if row is None:
        raise HTTPException(404, "便签不存在")
    if row["owner"] != user:
        raise HTTPException(403, "只能操作自己的便签")


def _maybe_schedule_weather(db):
    human_count = db.execute("SELECT COUNT(*) FROM notes WHERE kind='note'").fetchone()[0]
    row = db.execute("SELECT note_count FROM wall_weather WHERE id=1").fetchone()
    last_count = row["note_count"] if row else -1
    if (human_count == 1 and last_count == 0) or (human_count == 0 and last_count > 0) or abs(human_count - last_count) >= 3:
        enqueue_agent_job({"type": "weather", "force": False})


def _should_console(db, est_sentiment: str) -> bool:
    if est_sentiment != "negative":
        return False
    now = time.monotonic()
    if now - app.state.last_consolation_at < CONSOLATION_COOLDOWN:
        return False
    recent = db.execute("SELECT kind, sentiment FROM notes ORDER BY id DESC LIMIT 5").fetchall()
    consecutive_negatives = 0
    for row in recent:
        if row["kind"] == "agent":
            break
        if row["sentiment"] == "negative":
            consecutive_negatives += 1
        else:
            break
    if consecutive_negatives >= 2:
        app.state.last_consolation_at = now
        return True
    return False


@app.post("/api/notes")
async def create(note: NewNote, request: Request):
    now = int(time.time())
    est = estimate(note.body)
    should_reply = is_mentioned(note.body)
    should_console = False
    with database() as db:
        user = identity(db, request)
        # Never reuse a deleted id: open tabs and in-flight model jobs may still reference it.
        note_id = db.execute("""UPDATE note_sequence SET last_id=MAX(last_id,
            (SELECT COALESCE(MAX(id),0) FROM notes))+1 WHERE singleton=1 RETURNING last_id""").fetchone()[0]
        db.execute("INSERT INTO notes(id,owner,body,x,y,color,created,updated,sentiment) VALUES(?,?,?,?,?,?,?,?,?)",
                   (note_id, user["id"], note.body, note.x, note.y, note.color, now, now, est))
        if not should_reply:
            should_console = _should_console(db, est)
        _maybe_schedule_weather(db)

    live_drafts.pop(user["id"], None)
    invalidate_board()
    wake()
    app.state.jobs.set()
    if should_reply:
        enqueue_agent_job({
            "type": "reply",
            "question": note.body,
            "author_name": user["name"],
            "anchor_id": note_id,
            "is_consolation": False,
        })
    elif should_console:
        enqueue_agent_job({
            "type": "reply",
            "question": note.body,
            "author_name": user["name"],
            "anchor_id": note_id,
            "is_consolation": True,
        })
    return {"id": note_id}


@app.patch("/api/notes/{note}")
async def edit(note: int, data: Edit, request: Request):
    with database() as db:
        user = identity(db, request)
        owner_check(db, note, user["id"])
        cur = db.execute(
            "UPDATE notes SET body=?,sentiment=?,classifier='',attempts=0,retry_after=0,version=version+1,updated=? WHERE id=? AND version=?",
            (data.body, estimate(data.body), int(time.time()), note, data.version))
        if not cur.rowcount:
            raise HTTPException(409, "便签已在其他窗口修改，请复制草稿后重新打开")
    invalidate_board()
    app.state.jobs.set()
    if is_mentioned(data.body):
        enqueue_agent_job({
            "type": "reply",
            "question": data.body,
            "author_name": user["name"],
            "anchor_id": note,
            "is_consolation": False,
        })
    wake()
    return {"ok": True}


@app.delete("/api/notes/{note}")
async def delete_note(note: int, request: Request, version: int | None = None):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        owner_check(db, note, identity(db, request)["id"])
        db.execute("DELETE FROM likes WHERE note=?", (note,))
        result = db.execute("DELETE FROM notes WHERE id=? AND (? IS NULL OR version=?)",
                            (note, version, version))
        if not result.rowcount:
            raise HTTPException(409, "便签内容已更新，请重新确认删除")
        _maybe_schedule_weather(db)
    live_positions.pop(note, None)
    invalidate_board()
    wake()
    return {"ok": True}


@app.put("/api/notes/{note}/position")
async def move(note: int, data: MovePosition, request: Request):
    now_ts = int(time.time())
    mono_ts = time.monotonic()
    with database() as db:
        user_id = identity(db, request)["id"]
        row = db.execute("SELECT owner, kind, x, y FROM notes WHERE id=?", (note,)).fetchone()
        if row is None:
            raise HTTPException(404, "便签不存在")
        if row["owner"] != user_id and row["kind"] != "agent":
            raise HTTPException(403, "只能移动自己的便签或鹰小言卡片")
        if grouped_layout(db):
            raise HTTPException(409, "请先恢复自由布局，再拖动便签")

        dx = data.x - float(row["x"])
        dy = data.y - float(row["y"])
        children = db.execute(
            "SELECT id, x, y FROM notes WHERE reply_to=? AND kind='agent'",
            (note,),
        ).fetchall()

        if data.final:
            db.execute("UPDATE notes SET x=?,y=?,updated=? WHERE id=?", (data.x, data.y, now_ts, note))
            for child in children:
                cx = min(1430.0, max(18.0, float(child["x"]) + dx))
                cy = min(628.0, max(24.0, float(child["y"]) + dy))
                db.execute("UPDATE notes SET x=?,y=?,updated=? WHERE id=?", (cx, cy, now_ts, child["id"]))

    if data.final:
        live_positions.pop(note, None)
        for child in children:
            live_positions.pop(child["id"], None)
        invalidate_board()
    else:
        live_positions[note] = (data.x, data.y, user_id, mono_ts)
        for child in children:
            cx = min(1430.0, max(18.0, float(child["x"]) + dx))
            cy = min(628.0, max(24.0, float(child["y"]) + dy))
            live_positions[child["id"]] = (cx, cy, user_id, mono_ts)
    wake()
    return {"ok": True}


@app.put("/api/notes/{note}/like")
async def like(note: int, data: Like, request: Request):
    with database() as db:
        user = identity(db, request)["id"]
        if not db.execute("SELECT 1 FROM notes WHERE id=?", (note,)).fetchone():
            raise HTTPException(404, "便签不存在")
        if data.liked:
            db.execute("INSERT OR IGNORE INTO likes VALUES(?,?)", (note, user))
        else:
            db.execute("DELETE FROM likes WHERE note=? AND user=?", (note, user))
    invalidate_board()
    wake()
    return {"ok": True}


@app.post("/api/agent/summon")
async def summon_agent(data: SummonRequest, request: Request):
    check_rate_limit(request, "agent_summon", AGENT_RATE_LIMIT)
    with database() as db:
        user = identity(db, request)
    enqueue_agent_job({
        "type": "reply",
        "question": data.prompt,
        "author_name": user["name"],
        "anchor_id": None,
        "is_consolation": False,
    })
    return {"ok": True, "queued": True}


@app.post("/api/agent/weather")
async def refresh_weather(request: Request):
    with database() as db:
        identity(db, request)
    now = time.monotonic()
    if os.getenv("DISABLE_RATE_LIMIT") != "1" and now - app.state.last_weather_at < WEATHER_COOLDOWN:
        raise HTTPException(429, "气象台刚更新过，请稍后再试")
    app.state.last_weather_at = now
    enqueue_agent_job({"type": "weather", "force": True})
    return {"ok": True, "queued": True}


@app.put("/api/draft")
async def update_draft(data: DraftState, request: Request):
    with database() as db:
        user = identity(db, request)
    if data.active:
        live_drafts[user["id"]] = (user["name"], data.x, data.y, data.color, time.monotonic())
    else:
        live_drafts.pop(user["id"], None)
    wake()
    return {"ok": True}


class Layout(BaseModel):
    grouped: bool


def grouped_layout(db) -> bool:
    return bool(db.execute("SELECT grouped FROM wall_layout WHERE id=1").fetchone()[0])


@app.put("/api/layout")
async def layout(data: Layout, request: Request):
    with database() as db:
        identity(db, request)
        db.execute("UPDATE wall_layout SET grouped=? WHERE id=1", (data.grouped,))
    if data.grouped:
        live_positions.clear()
    invalidate_board()
    wake()
    return {"grouped": data.grouped}


def load_board(db) -> dict:
    global _board_cache
    if _board_cache is not None:
        return _board_cache
    rows = db.execute("""SELECT n.*, u.name, u.is_bot FROM notes n
        JOIN users u ON u.id = n.owner
        ORDER BY n.id""").fetchall()
    likers: dict[int, set[int]] = defaultdict(set)
    for row in db.execute("SELECT note, user FROM likes"):
        likers[row["note"]].add(row["user"])
    notes = []
    for row in rows:
        item = dict(row)
        item["is_bot"] = bool(item.get("is_bot"))
        item["likes"] = len(likers[item["id"]])
        notes.append(item)

    weather_row = db.execute("SELECT * FROM wall_weather WHERE id=1").fetchone()
    weather = None
    if weather_row:
        try:
            tags = json.loads(weather_row["hot_tags"] or "[]")
        except ValueError:
            tags = []
        weather = {
            "weather": weather_row["weather"],
            "mood_index": weather_row["mood_index"],
            "headline": weather_row["headline"],
            "bulletin": weather_row["bulletin"],
            "hot_tags": tags if isinstance(tags, list) else [],
            "updated": weather_row["updated"],
            "engine": weather_row["engine"],
        }

    _board_cache = {
        "grouped": grouped_layout(db),
        "notes": notes,
        "likers": dict(likers),
        "weather": weather,
    }
    return _board_cache


def prune_live_state():
    now = time.monotonic()
    active_users = {uid for uid, _ in listeners.values()}
    expired_pos = [
        note_id for note_id, (_, _, owner_id, ts) in live_positions.items()
        if now - ts > LIVE_POSITION_TTL or (active_users and owner_id not in active_users)
    ]
    for note_id in expired_pos:
        live_positions.pop(note_id, None)

    expired_drafts = [
        uid for uid, (_, _, _, _, ts) in live_drafts.items()
        if now - ts > LIVE_DRAFT_TTL or (active_users and uid not in active_users)
    ]
    for uid in expired_drafts:
        live_drafts.pop(uid, None)


def snapshot(db, user_id: int) -> dict:
    board = load_board(db)
    prune_live_state()
    likers = board["likers"]
    grouped = board["grouped"]
    notes = []
    for item in board["notes"]:
        entry = dict(item)
        if not grouped and entry["id"] in live_positions:
            lx, ly, _, _ = live_positions[entry["id"]]
            entry["x"] = lx
            entry["y"] = ly
        entry["liked"] = 1 if user_id in likers.get(entry["id"], ()) else 0
        notes.append(entry)

    online_humans = [{"id": i, "name": n, "is_bot": False} for i, n in sorted(set(listeners.values()))]
    agent_id = getattr(app.state, "agent_id", None)
    online = ([{"id": agent_id, "name": AGENT_NAME, "is_bot": True}] if agent_id else []) + online_humans
    drafts = [
        {"user_id": uid, "name": name, "x": dx, "y": dy, "color": color}
        for uid, (name, dx, dy, color, _) in live_drafts.items()
        if uid != user_id
    ]
    return {
        "engine": MODEL if api_key() else None,
        "revision": REVISION,
        "grouped": grouped,
        "notes": notes,
        "drafts": drafts,
        "online": online,
        "weather": board["weather"],
        "agent_status": getattr(app.state, "agent_status", ""),
    }


@app.get("/api/events")
async def events(request: Request):
    with database() as db:
        user = identity(db, request)

    async def stream():
        event = asyncio.Event()
        listeners[event] = (user["id"], user["name"])
        wake()
        try:
            while True:
                with database() as db:
                    try:
                        identity(db, request)
                    except HTTPException:
                        payload = None
                    else:
                        payload = snapshot(db, user["id"]) if event.is_set() else {}
                if payload is None:
                    yield "event: expired\ndata: {}\n\n"
                    break
                event.clear()
                yield ("data: " + json.dumps(payload, ensure_ascii=False) + "\n\n") if payload else ": ping\n\n"
                try:
                    await asyncio.wait_for(event.wait(), 12)
                except asyncio.TimeoutError:
                    pass
        finally:
            listeners.pop(event, None)
            if not any(uid == user["id"] for uid, _ in listeners.values()):
                for nid in [k for k, (_, _, oid, _) in live_positions.items() if oid == user["id"]]:
                    live_positions.pop(nid, None)
                live_drafts.pop(user["id"], None)
            wake()

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


app.mount("/", StaticFiles(directory=ROOT / "static", html=True), name="wall")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8000")))
