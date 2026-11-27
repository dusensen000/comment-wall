import json
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app as wall_app
import minimax_sentiment
import sentiment
import wall_agent


@pytest.fixture()
def wall_env(tmp_path, monkeypatch):
    db_path = tmp_path / "test_wall.sqlite3"
    monkeypatch.setattr(wall_app, "DATABASE", db_path)
    monkeypatch.setenv("DISABLE_RATE_LIMIT", "1")
    monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
    monkeypatch.setattr(minimax_sentiment, "PERSONAL_KEY", "")
    wall_app.reset_runtime_state()
    return db_path


def register(client: TestClient, name: str, password: str = "secret123"):
    return client.post("/api/register", json={"name": name, "password": password})


def wait_for_agent(user_id: int, predicate, timeout: float = 2.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with wall_app.database() as db:
            snap = wall_app.snapshot(db, user_id)
        if predicate(snap):
            return snap
        time.sleep(0.02)
    raise AssertionError("Timed out waiting for background agent task")


def test_health_and_static_toolbar(wall_env):
    with TestClient(wall_app.app) as client:
        res = client.get("/healthz")
        assert res.status_code == 200
        assert res.json()["ok"] is True
        assert res.json()["agent"] == "鹰小言"

        html = client.get("/").text
        assert 'data-mode="add"' in html
        assert 'data-mode="like"' in html
        assert 'data-mode="move"' in html
        assert 'id="organize"' in html
        assert 'id="weather-bar"' in html
        assert 'id="summon-agent"' in html
        assert 'id="links"' in html


def test_auth_and_rate_limit(wall_env, monkeypatch):
    with TestClient(wall_app.app) as client:
        assert client.get("/api/me").status_code == 401
        assert client.post("/api/notes", json={"x": 100, "y": 100, "body": "hi", "color": 0}).status_code == 401
        assert client.put("/api/layout", json={"grouped": True}).status_code == 401
        assert client.post("/api/agent/summon", json={"prompt": "hi"}).status_code == 401
        assert client.post("/api/agent/weather").status_code == 401

        assert register(client, "鹰小言").status_code == 409
        assert client.post("/api/login", json={"name": "鹰小言", "password": "secret123"}).status_code == 401

        assert register(client, "Alice").status_code == 200
        assert register(client, "alice").status_code == 409
        assert register(client, "Bad\nName").status_code == 422

        assert client.post("/api/logout").status_code == 200
        assert client.get("/api/me").status_code == 401

        assert client.post("/api/login", json={"name": "Alice", "password": "wrongpw"}).status_code == 401
        assert client.post("/api/login", json={"name": "Alice", "password": "secret123"}).status_code == 200
        assert client.get("/api/me").json()["name"] == "Alice"

        monkeypatch.setenv("DISABLE_RATE_LIMIT", "0")
        monkeypatch.setattr(wall_app, "AUTH_RATE_LIMIT", 2)
        wall_app._auth_attempts.clear()
        assert client.post("/api/login", json={"name": "Alice", "password": "wrongpw"}).status_code == 401
        assert client.post("/api/login", json={"name": "Alice", "password": "wrongpw"}).status_code == 401
        assert client.post("/api/login", json={"name": "Alice", "password": "wrongpw"}).status_code == 429


def test_ownership_crud_likes_and_optimistic_lock(wall_env):
    with TestClient(wall_app.app) as client_a, TestClient(wall_app.app) as client_b:
        user_a = register(client_a, "张三").json()
        user_b = register(client_b, "李四").json()

        created = client_a.post("/api/notes", json={"x": 200, "y": 180, "body": "新工具非常高效实用！", "color": 1})
        assert created.status_code == 200
        note_id = created.json()["id"]
        assert note_id == 1

        # User B cannot edit, move, or delete A's note
        assert client_b.patch(f"/api/notes/{note_id}", json={"body": "篡改", "version": 1}).status_code == 403
        assert client_b.put(f"/api/notes/{note_id}/position", json={"x": 300, "y": 300}).status_code == 403
        assert client_b.delete(f"/api/notes/{note_id}?version=1").status_code == 403

        # User B can like/unlike idempotently
        assert client_b.put(f"/api/notes/{note_id}/like", json={"liked": True}).status_code == 200
        assert client_b.put(f"/api/notes/{note_id}/like", json={"liked": True}).status_code == 200

        with wall_app.database() as db:
            snap_a = wall_app.snapshot(db, user_a["id"])
            snap_b = wall_app.snapshot(db, user_b["id"])
        assert snap_a["notes"][0]["likes"] == 1
        assert snap_a["notes"][0]["liked"] == 0
        assert snap_b["notes"][0]["liked"] == 1
        assert snap_a["notes"][0]["sentiment"] == "positive"

        # Optimistic lock conflict on stale version
        assert client_a.patch(f"/api/notes/{note_id}", json={"body": "更新后：卡顿严重", "version": 1}).status_code == 200
        assert client_a.patch(f"/api/notes/{note_id}", json={"body": "旧版本冲突", "version": 1}).status_code == 409
        assert client_a.delete(f"/api/notes/{note_id}?version=1").status_code == 409

        with wall_app.database() as db:
            snap_after = wall_app.snapshot(db, user_a["id"])
        assert snap_after["notes"][0]["sentiment"] == "negative"
        assert snap_after["notes"][0]["version"] == 2

        # Delete with matching version and ensure ID is not reused
        assert client_a.delete(f"/api/notes/{note_id}?version=2").status_code == 200
        second = client_b.post("/api/notes", json={"x": 220, "y": 220, "body": "请问通知发了吗？", "color": 2})
        assert second.status_code == 200
        assert second.json()["id"] == 2


def test_drag_ephemeral_vs_persisted_and_layout_persistence(wall_env):
    with TestClient(wall_app.app) as client:
        user = register(client, "王五").json()
        note_id = client.post("/api/notes", json={"x": 100, "y": 120, "body": "拖动测试", "color": 0}).json()["id"]

        # In-flight drag sample updates snapshot without writing SQLite
        assert client.put(f"/api/notes/{note_id}/position", json={"x": 450, "y": 320, "final": False}).status_code == 200
        with wall_app.database() as db:
            row = db.execute("SELECT x, y FROM notes WHERE id=?", (note_id,)).fetchone()
            snap = wall_app.snapshot(db, user["id"])
        assert (row["x"], row["y"]) == (100, 120)
        assert (snap["notes"][0]["x"], snap["notes"][0]["y"]) == (450, 320)

        # Final drop writes to SQLite
        assert client.put(f"/api/notes/{note_id}/position", json={"x": 520, "y": 360, "final": True}).status_code == 200
        with wall_app.database() as db:
            row = db.execute("SELECT x, y FROM notes WHERE id=?", (note_id,)).fetchone()
        assert (row["x"], row["y"]) == (520, 360)

        # Grouped mode disables move
        assert client.put("/api/layout", json={"grouped": True}).status_code == 200
        assert client.put(f"/api/notes/{note_id}/position", json={"x": 600, "y": 400}).status_code == 409

    # Restart app on same SQLite file: data and layout remain persisted
    with TestClient(wall_app.app) as client_restarted:
        assert client_restarted.post("/api/login", json={"name": "王五", "password": "secret123"}).status_code == 200
        with wall_app.database() as db:
            snap = wall_app.snapshot(db, 1)
        assert snap["grouped"] is True
        assert any(n["id"] == note_id and (n["x"], n["y"]) == (520, 360) for n in snap["notes"])


def test_agent_mention_consolation_and_weather(wall_env):
    with TestClient(wall_app.app) as client:
        user = register(client, "赵六").json()
        # Mentioning @鹰小言 creates an agent reply card near the triggering note
        res = client.post("/api/notes", json={"x": 240, "y": 160, "body": "@鹰小言 总结一下当前墙面", "color": 0})
        assert res.status_code == 200
        trigger_id = res.json()["id"]

        snap = wait_for_agent(
            user["id"],
            lambda s: any(n["kind"] == "agent" and n["reply_to"] == trigger_id for n in s["notes"]),
        )
        assert any(u["is_bot"] and u["name"] == "鹰小言" for u in snap["online"])
        agent_note = next(n for n in snap["notes"] if n["kind"] == "agent")
        assert agent_note["name"] == "鹰小言"

        # Users cannot edit or delete agent notes, but can like and reposition them
        assert client.patch(f"/api/notes/{agent_note['id']}", json={"body": "改", "version": 1}).status_code == 403
        assert client.delete(f"/api/notes/{agent_note['id']}").status_code == 403
        assert client.put(f"/api/notes/{agent_note['id']}/like", json={"liked": True}).status_code == 200
        assert client.put(f"/api/notes/{agent_note['id']}/position", json={"x": 360, "y": 240, "final": True}).status_code == 200
        with wall_app.database() as db:
            moved_agent = db.execute("SELECT x, y FROM notes WHERE id=?", (agent_note["id"],)).fetchone()
        assert (moved_agent["x"], moved_agent["y"]) == (360, 240)
        agent_note["x"], agent_note["y"] = 360, 240

        # Moving the parent note follows through to its linked agent reply (both ephemeral and persisted)
        ax0, ay0 = agent_note["x"], agent_note["y"]
        assert client.put(f"/api/notes/{trigger_id}/position", json={"x": 340, "y": 210, "final": False}).status_code == 200
        with wall_app.database() as db:
            live_snap = wall_app.snapshot(db, user["id"])
        live_agent = next(n for n in live_snap["notes"] if n["id"] == agent_note["id"])
        assert (live_agent["x"], live_agent["y"]) == (ax0 + 100, ay0 + 50)

        assert client.put(f"/api/notes/{trigger_id}/position", json={"x": 390, "y": 260, "final": True}).status_code == 200
        with wall_app.database() as db:
            persisted_agent = db.execute("SELECT x, y FROM notes WHERE id=?", (agent_note["id"],)).fetchone()
        assert (persisted_agent["x"], persisted_agent["y"]) == (ax0 + 150, ay0 + 100)

        # Summoning directly via /api/agent/summon
        assert client.post("/api/agent/summon", json={"prompt": "给大家鼓鼓劲"}).status_code == 200
        snap2 = wait_for_agent(
            user["id"],
            lambda s: sum(1 for n in s["notes"] if n["kind"] == "agent") >= 2,
        )
        assert len([n for n in snap2["notes"] if n["kind"] == "agent"]) >= 2

        # Two consecutive negative notes trigger one consolation card (and do not spam on a third)
        client.post("/api/notes", json={"x": 400, "y": 200, "body": "审批流程太慢了，卡顿严重", "color": 2})
        client.post("/api/notes", json={"x": 500, "y": 240, "body": "会议室太吵太闷，效率低", "color": 2})
        snap3 = wait_for_agent(
            user["id"],
            lambda s: sum(1 for n in s["notes"] if n["kind"] == "agent") >= 3,
        )
        before_count = sum(1 for n in snap3["notes"] if n["kind"] == "agent")
        client.post("/api/notes", json={"x": 600, "y": 260, "body": "内训内容太水太糟糕", "color": 2})
        time.sleep(0.15)
        with wall_app.database() as db:
            after_count = sum(1 for n in wall_app.snapshot(db, user["id"])["notes"] if n["kind"] == "agent")
        assert after_count == before_count

        # Refresh weather bulletin
        assert client.post("/api/agent/weather").status_code == 200
        snap4 = wait_for_agent(
            user["id"],
            lambda s: s["weather"] and "条反馈" in s["weather"]["bulletin"],
        )
        assert snap4["weather"]["weather"] in wall_agent.WEATHER_KINDS
        assert len(snap4["weather"]["hot_tags"]) >= 1


def test_agent_json_parsing_and_anti_overlap(monkeypatch):
    monkeypatch.setenv("MINIMAX_API_KEY", "dummy-key")
    with patch(
        "wall_agent.chat_completion",
        return_value='```json\n{"reply": "茶水间已备好冰美式！"}\n```',
    ):
        text, label = wall_agent.generate_reply("好累", [{"name": "A", "sentiment": "negative", "likes": 3, "body": "加班"}], "A")
        assert text == "茶水间已备好冰美式！"
        assert label == "neutral"

    with patch(
        "wall_agent.chat_completion",
        return_value='{"weather": "sunny", "mood_index": 88, "headline": "晴空万里", "bulletin": "大家都很开心", "hot_tags": ["点赞新系统", "静音舱"]}',
    ):
        weather = wall_agent.generate_weather([{"name": "A", "sentiment": "positive", "likes": 5, "body": "赞"}])
        assert weather["weather"] == "sunny"
        assert weather["mood_index"] == 88
        assert weather["hot_tags"] == ["点赞新系统", "静音舱"]

    existing = [{"x": 240, "y": 160}, {"x": 580, "y": 160}]
    px, py = wall_agent.pick_spot(existing, anchor={"x": 240, "y": 160})
    assert 18 <= px <= 1430 and 24 <= py <= 628
    assert all(abs(px - n["x"]) >= 340 or abs(py - n["y"]) >= 256 for n in existing)


def test_live_ghost_draft_lifecycle(wall_env):
    with TestClient(wall_app.app) as client_a, TestClient(wall_app.app) as client_b:
        assert client_a.put("/api/draft", json={"active": True}).status_code == 401
        user_a = register(client_a, "甲同学").json()
        user_b = register(client_b, "乙同学").json()

        # B opens a draft -> A sees B's ghost box, B does not see own ghost box
        assert client_b.put("/api/draft", json={"active": True, "x": 410, "y": 280, "color": 3}).status_code == 200
        with wall_app.database() as db:
            snap_a = wall_app.snapshot(db, user_a["id"])
            snap_b = wall_app.snapshot(db, user_b["id"])
        assert len(snap_a["drafts"]) == 1
        assert snap_a["drafts"][0]["name"] == "乙同学"
        assert (snap_a["drafts"][0]["x"], snap_a["drafts"][0]["y"]) == (410, 280)
        assert snap_b["drafts"] == []

        # Publishing clears the ghost draft atomically
        assert client_b.post("/api/notes", json={"x": 410, "y": 280, "body": "正式提交！", "color": 3}).status_code == 200
        with wall_app.database() as db:
            snap_a_after = wall_app.snapshot(db, user_a["id"])
        assert snap_a_after["drafts"] == []

        # Canceling clears the ghost draft
        assert client_b.put("/api/draft", json={"active": True, "x": 200, "y": 180, "color": 1}).status_code == 200
        assert client_b.put("/api/draft", json={"active": False}).status_code == 200
        with wall_app.database() as db:
            assert wall_app.snapshot(db, user_a["id"])["drafts"] == []


def test_offline_sentiment_classifier():
    assert sentiment.classify("系统流畅实用，节省时间，建议全公司推广！") == "positive"
    assert sentiment.classify("卡顿崩溃太慢了，体验差，急需改善。") == "negative"
    assert sentiment.classify("请问周会改到几点开始？") == "neutral"
    assert sentiment.classify("这个方案并不是很好，有点麻烦") == "negative"
    assert sentiment.classify("虽然空间紧张，但是休息区安静舒服") == "positive"
    assert sentiment.classify("好像存在一些差异，需要做稳定性测试") == "neutral"


def test_minimax_response_parsing(monkeypatch):
    minimax_sentiment.classify_with_model.cache_clear()
    monkeypatch.setenv("MINIMAX_API_KEY", "dummy-key")

    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.read.return_value = json.dumps({
        "base_resp": {"status_code": 0},
        "choices": [{
            "finish_reason": "stop",
            "message": {"content": "<think>反讽吐槽</think>\nNegative."}
        }]
    }).encode()

    mock_conn = MagicMock()
    mock_conn.getresponse.return_value = mock_resp

    with patch("minimax_sentiment.http.client.HTTPSConnection", return_value=mock_conn):
        assert minimax_sentiment.classify_with_model("真棒，又闪退了") == "negative"
