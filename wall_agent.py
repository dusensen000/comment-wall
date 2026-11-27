"""Resident wall Agent ("鹰小言") and live mood weather bulletin."""
import json
import logging
import re
import secrets

from minimax_sentiment import MODEL, ClassificationError, api_key, chat_completion

logger = logging.getLogger("comment_wall.agent")

AGENT_NAME = "鹰小言"
MENTION_TOKENS = ("@鹰小言", "@小言")
WEATHER_KINDS = {"sunny", "partly_cloudy", "cloudy", "rainy", "stormy"}

REPLY_PROMPT = """你是鹰眼智能实时评论墙的驻墙数字同事「鹰小言」。
唐山总部与各地分支机构的员工会在这里畅所欲言、吐槽或提建议。
你的性格：真诚、幽默、有同理心、说话简洁有力，不打官腔，能把员工痛点接住或提炼成轻量共鸣。
输入 JSON 包含：author（发言人）、question（触发文本或提问）、is_consolation（是否情绪安抚）、notes（近期墙上便签摘要）。
要求：
1. 严格结合墙上真实便签内容回复，不要编造不存在的公司政策或承诺。
2. 控制在 40~140 个汉字之间，适合贴在便签卡片上直接阅读。
3. 必须只输出合法 JSON：{"reply": "你的便签正文"}。"""

WEATHER_PROMPT = """你是鹰眼智能评论墙的「今日情绪气象台播报员」。
根据员工便签列表和情绪统计，生成幽默又有洞察力的实时气象墙报。
必须只输出合法 JSON：
{
  "weather": "sunny | partly_cloudy | cloudy | rainy | stormy 五选一",
  "mood_index": 0到100之间的整数(越积极越高),
  "headline": "不超过20字的趣味气象标题，如：多云转晴 · 茶水间呼唤冰美式",
  "bulletin": "不超过75字的热梗总结，点出当前壁报上的亮点好评或集中吐槽",
  "hot_tags": ["2到4个不超过7字的短热词标签"]
}"""

TOPIC_KEYWORDS = [
    ("财务审批", ("财务", "报销", "审批", "打款")),
    ("通风环境", ("通风", "二氧化碳", "犯困", "工位", "静音舱", "吵")),
    ("加班风气", ("加班", "时长", "表演", "内耗")),
    ("跨组协作", ("沟通", "边界", "KPI", "协作")),
    ("薪酬成长", ("倒挂", "调薪", "薪酬", "HR", "骨干")),
    ("内训实战", ("内训", "课程", "理论", "实战")),
]


def is_mentioned(body: str) -> bool:
    return any(token in body for token in MENTION_TOKENS)


def ensure_agent_user(db) -> int:
    row = db.execute("SELECT id, is_bot FROM users WHERE name=?", (AGENT_NAME,)).fetchone()
    if row:
        if not row["is_bot"]:
            db.execute("UPDATE users SET is_bot=1 WHERE id=?", (row["id"],))
        return row["id"]
    # Random unusable digest prevents human login into the system bot account.
    cur = db.execute(
        "INSERT INTO users(name, salt, digest, is_bot) VALUES(?,?,?,1)",
        (AGENT_NAME, secrets.token_bytes(16), secrets.token_bytes(32)),
    )
    return cur.lastrowid


def pick_spot(existing_notes: list[dict], anchor: dict | None = None) -> tuple[float, float]:
    """Choose a non-overlapping canvas coordinate inside [18..1430] x [24..628]."""
    # Cards are 300x204 and rotate up to +-10deg (effective bounding box ~331x253).
    clear_x = 340.0
    clear_y = 256.0
    points = [(float(n["x"]), float(n["y"])) for n in existing_notes]
    candidates: list[tuple[float, float]] = []
    if anchor is not None:
        ax, ay = float(anchor["x"]), float(anchor["y"])
        offsets = [
            (clear_x, 0), (-clear_x, 0), (0, clear_y), (0, -clear_y),
            (clear_x, clear_y), (-clear_x, clear_y), (clear_x, -clear_y), (-clear_x, -clear_y),
            (360, 120), (-360, 120), (360, -120), (-360, -120),
        ]
        for dx, dy in offsets:
            cx = min(1430.0, max(18.0, ax + dx))
            cy = min(628.0, max(24.0, ay + dy))
            candidates.append((cx, cy))

    xs = list(range(18, 1431, 140)) + [1430]
    ys = list(range(24, 629, 110)) + [628]
    for gx in xs:
        for gy in ys:
            candidates.append((float(gx), float(gy)))

    if not points:
        return candidates[0] if candidates else (320.0, 220.0)

    def clears_all(pos: tuple[float, float]) -> bool:
        px, py = pos
        return all(abs(px - qx) >= clear_x or abs(py - qy) >= clear_y for qx, qy in points)

    valid = [c for c in candidates if clears_all(c)]
    if valid:
        if anchor is not None:
            ax, ay = float(anchor["x"]), float(anchor["y"])
            return min(valid, key=lambda c: ((c[0] - ax) / clear_x) ** 2 + ((c[1] - ay) / clear_y) ** 2)
        return max(valid, key=lambda c: min(((c[0] - qx) / clear_x) ** 2 + ((c[1] - qy) / clear_y) ** 2 for qx, qy in points))

    # Fallback on a crowded wall: pick the spot with the widest bounding-box clearance.
    return max(
        candidates,
        key=lambda c: min(max(abs(c[0] - qx) - clear_x, abs(c[1] - qy) - clear_y) for qx, qy in points),
    )


def _extract_json(text: str) -> dict | None:
    cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        parsed = json.loads(cleaned[start:end + 1])
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _summarize_notes(wall_notes: list[dict], limit: int = 24) -> list[dict]:
    recent = wall_notes[-limit:]
    return [
        {
            "author": n.get("name", ""),
            "sentiment": n.get("sentiment", "neutral"),
            "likes": int(n.get("likes", 0)),
            "body": str(n.get("body", ""))[:160],
        }
        for n in recent
    ]


def _fallback_reply(question: str, wall_notes: list[dict], author_name: str, is_consolation: bool) -> tuple[str, str]:
    total = len(wall_notes)
    pos = sum(1 for n in wall_notes if n.get("sentiment") == "positive")
    neg = sum(1 for n in wall_notes if n.get("sentiment") == "negative")
    top = max(wall_notes, key=lambda n: int(n.get("likes", 0)), default=None)
    if is_consolation:
        return (
            f"@{author_name} 收到信号！先递上一杯虚拟冰美式☕ 大家在墙上吐出的痛点我都记在小本本里了，希望高赞建议能尽快传到对应同学手里～",
            "neutral",
        )
    if any(k in question for k in ("总结", "汇总", "概览", "热点", "趋势")):
        top_hint = f"目前最受关注的是「{top['body'][:24]}…」（{top['likes']} 赞）。" if top and top.get("likes") else ""
        return (
            f"@{author_name} 汇报！当前墙上共有 {total} 条真实反馈（正面 {pos} / 负面 {neg}）。{top_hint} 欢迎继续点赞把关键诉求顶上去！",
            "neutral",
        )
    return (
        f"@{author_name} 鹰小言已收到呼叫！我看大家正围绕 {total} 条意见热烈讨论，这条思路很实在，大家觉得赞同的可以右下角点个赞支持一下 👀",
        "neutral",
    )


def generate_reply(
    question: str,
    wall_notes: list[dict],
    author_name: str,
    *,
    is_consolation: bool = False,
) -> tuple[str, str]:
    if api_key():
        payload = json.dumps(
            {
                "author": author_name,
                "question": question[:300],
                "is_consolation": is_consolation,
                "notes": _summarize_notes(wall_notes),
            },
            ensure_ascii=False,
        )
        try:
            raw = chat_completion(REPLY_PROMPT, payload, max_tokens=1024, temperature=0.55)
            data = _extract_json(raw)
            if data and isinstance(data.get("reply"), str) and data["reply"].strip():
                return data["reply"].strip()[:420], "neutral"
            if raw.strip():
                return raw.strip()[:420], "neutral"
        except ClassificationError as error:
            logger.warning("Agent reply generation fell back to local template: %s", error)
    return _fallback_reply(question, wall_notes, author_name, is_consolation)


def _fallback_weather(wall_notes: list[dict]) -> dict:
    total = len(wall_notes)
    if total == 0:
        return {
            "weather": "partly_cloudy",
            "mood_index": 75,
            "headline": "晴空待贴 · 等你抢下第一张贴纸",
            "bulletin": "评论墙刚打扫干净，唐山总部和各地分支的小伙伴快来畅所欲言！",
            "hot_tags": ["抢沙发", "畅所欲言"],
            "engine": "local",
        }
    pos = sum(1 for n in wall_notes if n.get("sentiment") == "positive")
    neu = sum(1 for n in wall_notes if n.get("sentiment") == "neutral")
    neg = total - pos - neu
    mood_index = max(15, min(95, round((pos * 100 + neu * 55 + neg * 15) / total)))
    if mood_index >= 75:
        weather = "sunny"
        headline = "阳光明媚 · 墙上好评如潮"
    elif mood_index >= 55:
        weather = "partly_cloudy"
        headline = "多云转晴 · 有夸有吐气氛活跃"
    elif mood_index >= 38:
        weather = "cloudy"
        headline = "阴云微聚 · 建议与吐槽齐飞"
    else:
        weather = "rainy"
        headline = "阵雨预警 · 急需茶水间投喂加血"

    corpus = " ".join(str(n.get("body", "")) for n in wall_notes)
    tags = [label for label, keys in TOPIC_KEYWORDS if any(k in corpus for k in keys)][:3]
    if not tags:
        tags = ["员工心声", "实时互动"]
    top = max(wall_notes, key=lambda n: int(n.get("likes", 0)), default=None)
    top_text = f"高赞焦点「{top['body'][:18]}…」获 {top['likes']} 赞。" if top and int(top.get("likes", 0)) > 0 else ""
    bulletin = f"当前共 {total} 条反馈，正面 {pos} 条、负面 {neg} 条。{top_text}记得点击右下角爱心给共鸣建议投票！"
    return {
        "weather": weather,
        "mood_index": mood_index,
        "headline": headline,
        "bulletin": bulletin[:120],
        "hot_tags": tags,
        "engine": "local",
    }


def generate_weather(wall_notes: list[dict]) -> dict:
    if not wall_notes:
        return _fallback_weather(wall_notes)
    if api_key():
        counts = {
            "total": len(wall_notes),
            "positive": sum(1 for n in wall_notes if n.get("sentiment") == "positive"),
            "neutral": sum(1 for n in wall_notes if n.get("sentiment") == "neutral"),
            "negative": sum(1 for n in wall_notes if n.get("sentiment") == "negative"),
        }
        payload = json.dumps(
            {"stats": counts, "notes": _summarize_notes(wall_notes, limit=30)},
            ensure_ascii=False,
        )
        try:
            raw = chat_completion(WEATHER_PROMPT, payload, max_tokens=1024, temperature=0.5)
            data = _extract_json(raw)
            if data and isinstance(data.get("headline"), str) and isinstance(data.get("bulletin"), str):
                weather = data.get("weather")
                if weather not in WEATHER_KINDS:
                    weather = "partly_cloudy"
                try:
                    mood_index = max(0, min(100, int(data.get("mood_index", 60))))
                except (TypeError, ValueError):
                    mood_index = 60
                tags = data.get("hot_tags")
                if isinstance(tags, list):
                    clean_tags = [str(t).strip()[:12] for t in tags if str(t).strip()][:4]
                else:
                    clean_tags = []
                return {
                    "weather": weather,
                    "mood_index": mood_index,
                    "headline": data["headline"].strip()[:36],
                    "bulletin": data["bulletin"].strip()[:140],
                    "hot_tags": clean_tags or ["墙面热议"],
                    "engine": MODEL,
                }
        except ClassificationError as error:
            logger.warning("Agent weather generation fell back to local summary: %s", error)
    return _fallback_weather(wall_notes)
