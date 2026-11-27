"""Small offline classifier for short workplace comments, with explicit neutral fallback."""
import re
import unicodedata

# Long phrases take precedence over their component words.
POSITIVE = """
好 好用 好看 好评 喜爱 喜欢 满意 支持 感谢 谢谢 感激 赞 点赞 棒 优秀 出色
推荐 期待 靠谱 顺畅 流畅 方便 高效 实用 清晰 贴心 开心 高兴
欣喜 舒服 舒适 幸福 赞成 认可 鼓励 完美 惊喜 顺利 友好 漂亮
建议全公司推广 减少无效内耗 值得推广 值得肯定 快了很多 节省时间 解决了 有帮助 帮大忙 有底气
省心 满分 简洁 易用 给力 稳定 进步 有效 提升 太好了 不错 不赖
令人满意 赞同 热爱 愉快 舒心 欣赏 好评如潮 爱了 太赞了 真香 good great excellent love happy helpful smooth thanks 👍 😊 ❤️ 🎉 😍
"""
NEGATIVE = """
差 糟糕 失望 讨厌 反对 生气 愤怒 难受 烦恼 难用 难看 难懂
麻烦 卡顿 卡死 崩溃 闪退 出错 报错 失败 吐槽 差评 垃圾 离谱
低效 繁琐 混乱 浪费 内耗 过时 压抑 抱怨 担忧 担心 不满
不便 不足 不合理 不公平 不行 不稳定 反感 无语 无效
太差劲 差劲 太糟 很糟 恶心 可恶 极差 痛苦 难过 伤心 伤透 烦死 惨不忍睹 急需改善 糟透了 太慢 很慢 越来越慢 太吵 太贵 太累 昂贵 延迟严重 体验差 有待改进
成本极高 太拥挤 犯困 很难留住 过于理论化 很难受 受不了
bad terrible awful hate frustrating disappointed broken slow 👎 😡 😞 😠 😢
"""
WEIGHTS = {word: weight for words, weight in [(POSITIVE, 1), (NEGATIVE, -1)]
           for word in words.split()}
WEIGHTS.update(dict.fromkeys("还好 好像 好几 好友 做好 准备好 恰好 刚好 优缺点 好坏 好奇 最好".split(), 0))


def pattern(word):
    if word.isascii():
        return r"(?<![a-z])" + word + r"(?![a-z])"
    return re.escape(word)


TERMS = re.compile("|".join(pattern(w) for w in sorted(WEIGHTS, key=len, reverse=True)))
NEGATION = re.compile(r"(?:没有|并非|不是|不|没|未|无|\bnot\s+|\bnever\s+)"
                      r"(?:太|怎么|那么|特别|算|很|够|再|真的|觉得)?\s*$")
CONTRAST = re.compile(r"但是|然而|不过|但(?!凡)|\bbut\b")


def classify(body: str) -> str:
    text = unicodedata.normalize("NFKC", body).casefold()
    score = 0
    for sentence in re.split(r"[。！？!?；;\n]+", text):
        clauses = CONTRAST.split(sentence)
        for idx, clause in enumerate(clauses):
            subtotal = 0
            for match in TERMS.finditer(clause):
                before = clause[max(0, match.start() - 12):match.start()]
                # Exclude neutral compounds such as 好像、差异、稳定性测试.
                after = clause[match.end():]
                if (match[0] == "好" and after.startswith(("像", "几", "久", "多", "奇", "友", "处"))) or (
                    match[0] == "差" and after.startswith(("异", "距", "别", "旅", "值", "额"))) or (
                    match[0] == "稳定" and after.startswith("性测试")):
                    continue
                weight = WEIGHTS[match[0]]
                subtotal += -weight if NEGATION.search(before) else weight
            score += subtotal * (2 if idx else 1)
    return "positive" if score > 0 else "negative" if score < 0 else "neutral"
