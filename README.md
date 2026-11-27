# Comment Wall · 实时协作评论墙

一个轻量、零前端构建、可自托管的多人实时便签画布系统。基于 **FastAPI + SQLite (WAL) + Server-Sent Events (SSE)** 与原生 **HTML / CSS / JavaScript** 构建，支持实时多人协作、双层情感识别、智能三列整理，并内置驻墙 AI 数字同事「鹰小言」与「今日情绪气象台」。

---

## 效果展示

### 1. 自由画布、情绪气象台与「鹰小言」联动
> 展示顶部实时情绪概览、今日情绪气象台热梗播报、自由布局彩色贴纸，以及「鹰小言」AI 同事的关联连线与双向高亮效果。

![自由画布与鹰小言互动](docs/preview-canvas.png)

### 2. 一键「✦ 智能整理」三列视图
> 点击底部「智能整理」后，员工反馈自动按正面 / 中性 / 负面分列对齐（与顶部统计口径一致），针对性 AI 回复紧跟原便签排列在同列下方。

![智能整理三列视图](docs/preview-organize.png)

---

## 核心功能

### 1. 实时多人协作白板
* **账号与会话鉴权**：支持注册/登录/退出，密码采用随机 16 字节盐 + `PBKDF2-HMAC-SHA256`（60 万次迭代）哈希存储，会话以摘要入库并通过 `HttpOnly + SameSite=Strict` Cookie 维持，登录/注册接口内置滑动窗口限流。
* **在线成员感知**：左侧成员栏实时展示所有在线用户（同账号多标签页自动去重），支持点击查看当前在线全员名单。
* **即时画布交互**：
  * **新增模式**：点击画布空白处弹出彩色便签草稿，支持字数统计、`Ctrl/⌘ + Enter` 快捷发表与 `Esc` 取消；点击自己卡片可随时修改或删除。
  * **点赞模式 & 快捷爱心**：底部工具栏可切换点赞模式点击任意便签，也可在任意模式下直接点击卡片右下角爱心点赞/取消。
  * **拖动模式**：自由拖动自己发布的便签；移动过程中通过内存态坐标节流广播给所有在线成员，松手落点时持久化写库。
  * **权限与并发安全**：仅允许本人修改、拖动或删除自己的员工便签（服务端严格鉴权校验）；文本编辑与删除携带 `version` 乐观锁防多窗口覆盖冲突，ID 序列单调递增不复用。
* **全文阅读**：所有便签支持原地「展开全文 / 收起」操作（长文本卡片默认常显按钮），无需在狭小滚动区域内翻阅。

### 2. 情绪识别、概览与智能整理
* **双层情绪分析流水线**：
  * **即时初判（离线可用）**：内置中文职场情感规则引擎（支持长短语优先、否定词反转、转折加重与复合词消歧），新建或编辑时立即给出情绪色彩（正面浅绿 / 中性浅灰 / 负面浅红）。
  * **异步精判（可选接入 MiniMax）**：配置 `MINIMAX_API_KEY` 后，后台异步队列自动调用 `MiniMax-M2.7` 对反讽、隐晦抱怨等复杂语境进行二次校准，写回时校验便签版本防覆盖，并实时推送更新所有在线客户端。
* **顶部情绪概览**：实时统计员工建议总条数、三色占比条与正面/中性/负面百分比。
* **✦ 智能整理**：一键将共享画布切换为正面、中性、负面三列整齐排列（列计数与顶部情绪概览严格对齐），支持长列表自适应增高与平滑过渡动画，再点一次即可恢复所有人原来的自由布局。

---

## 特色亮点功能

### 1. 驻墙数字同事「鹰小言」
* **@ 自动补全与精准回复**：在编辑框输入 `@` 即弹出 `@鹰小言` 候选补全（支持 `Enter` / `Tab` / 点击一键补全），发表后后台结合当前画布上下文在非重叠空位（矩形安全边距避让）生成专属浅蓝紫 AI 回应卡片。
* **独立交互与快捷召唤**：点击左侧栏「鹰小言」AI 头像或顶部「✦ 呼叫鹰小言」，支持快捷提问或自定义问题上墙回复；连续出现多条负面吐槽时，鹰小言会在冷却保护下自动送出暖心安慰彩蛋。
* **空间关联与管理**：
  * 回复卡片顶部附带可点击引用条 `↪ 回复 XXX：「摘要…」`，点击可平滑滚动并脉冲高亮定位原便签；
  * 自由布局下画布底层绘制柔性 SVG 曲线虚线，悬停或聚焦任意一方时双方同步高亮；
  * 拖动原便签时，关联的「鹰小言」回复实时联动跟随；AI 卡片还支持单独移动整理与本地状态记忆折叠/展开。
  * 智能整理模式下，针对某条便签的 AI 回复会自动紧跟原便签排在同一情绪列下方，保持上下文连续性。

### 2. 今日情绪气象台
* 顶部播报条实时汇总墙面反馈，展示天气气象图标（☀️ / ⛅ / ☁️ / 🌧️ / ⛈️）、情绪指数（0–100）、趣味标题、热梗总结与热门话题标签。
* 随着反馈增减自动刷新，也可手动点击「↻ 更新气象」即时更新（未配置大模型密钥时自动切换本地话题聚类摘要，保证全功能离线可用）。

### 3. 「正在输入」幽灵虚线框
* 当成员点击画布空白处打开新便签编辑器时，其他在线用户的自由画布对应坐标上会实时出现带头像与呼吸动画的半透明虚线占位框（`XXX 正在写一条建议…`），既增强多人同屏协作临场感，又避免多人同时贴到同一位置。
* 发表便签时在同一轮同步中无缝切换为正式卡片，取消编辑、关闭网页或超时均会自动清理。

---

## 系统架构与目录结构

```mermaid
flowchart LR
    B1["浏览器 A / B (原生 JS + CSS)"] -- "HTTP 写操作 / 草稿心跳" --> API["FastAPI (app.py)"]
    API -- "SSE /api/events 实时快照" --> B1
    API -- "持久化读写 (WAL)" --> DB[("SQLite (wall.sqlite3)")]
    API -- "即时初判" --> Rule["离线规则引擎 (sentiment.py)"]
    API -- "异步队列" --> Clf["情绪校准 Worker"]
    API -- "异步队列" --> Bot["鹰小言 & 气象台 Worker (wall_agent.py)"]
    Clf --> MM["MiniMax-M2.7 API (minimax_sentiment.py)"]
    Bot --> MM
```

| 文件 / 目录 | 说明 |
| :--- | :--- |
| `app.py` | FastAPI 核心服务：账号鉴权、SSE 实时广播、公共快照缓存、内存态拖动/草稿同步、后台异步队列 |
| `wall_agent.py` | 「鹰小言」防重叠选址、回复生成、情绪安抚触发器与「今日情绪气象台」播报生成 |
| `sentiment.py` | 本地离线中文职场情感三分类规则引擎 |
| `minimax_sentiment.py` | MiniMax Chat Completions 客户端封装与带 `<think>` 清洗的分类推理（自带 LRU 缓存） |
| `static/` | 零构建前端资源（`index.html`、`wall.css`、`wall.js`、`preview.json` 及本地头像/Logo 素材） |
| `tests/test_wall.py` | 基于 `pytest` + `TestClient` 的集成与单元测试套件 |
| `Dockerfile` | 多架构轻量化容器构建文件（内置 `/healthz` 健康检查与 `/app/data` 持久化卷） |

---

## 快速开始

### 本地运行（需要 Python 3.11+）

**Windows PowerShell**
```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

**Linux / macOS**
```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

启动后访问 <http://127.0.0.1:8000>，点击右上角「登录」→「没有账号？注册」即可进入共享画布（未登录首页展示静态原型预览，新数据库从零条建议开始）。

### 启用 MiniMax 大模型能力（可选）

不配置密钥时，系统会以**离线规则 + 本地摘要**模式完整运行全部功能；如需启用 `MiniMax-M2.7` 进行高准确率语义情感校准与 AI 互动回复，请在启动前设置环境变量 `MINIMAX_API_KEY`（或在 `app.py` 同级创建被 `.gitignore` 忽略的 `local_settings.py` 并定义 `MINIMAX_API_KEY = "..."`）：

```powershell
# PowerShell 7
$env:MINIMAX_API_KEY = Read-Host -MaskInput "MiniMax API key"
.\.venv\Scripts\python.exe app.py
```

```sh
# Bash
export MINIMAX_API_KEY="your-api-key"
.venv/bin/python app.py
```

---

## Docker 部署

```sh
docker build -t comment-wall .
docker run -d --name comment-wall --restart unless-stopped \
  -p 8000:8000 \
  -e MINIMAX_API_KEY="your-api-key" \
  -v comment-wall-data:/app/data \
  comment-wall
```

> 若通过 Nginx 等反向代理公开部署，请对 `/api/events` 关闭响应缓冲（`proxy_buffering off;`）并将读取超时设为 `60s` 以上，同时设置 `COOKIE_SECURE=1`。

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `HOST` | `127.0.0.1`（容器内 `0.0.0.0`） | 监听地址 |
| `PORT` | `8000` | HTTP 监听端口 |
| `WALL_DB` | `data/wall.sqlite3` | SQLite 数据库存储路径 |
| `MINIMAX_API_KEY` | 空（离线降级） | MiniMax API 密钥（仅在服务端使用） |
| `MINIMAX_MODEL` | `MiniMax-M2.7` | 覆盖默认推理模型名称 |
| `COOKIE_SECURE` | 关闭 | 在 HTTPS 反向代理下设为 `1` |
| `DISABLE_RATE_LIMIT` | 关闭 | 设为 `1` 可关闭登录与 Agent 接口限流（仅建议用于测试） |

---

## 自动化测试

项目内置 9 组回归测试（覆盖鉴权与限流、所有权隔离、乐观锁冲突、拖动实时态与持久化、Agent 召唤/安抚/气象、防重叠选址、幽灵草稿框与情绪分类）：

```sh
pip install pytest httpx
pytest -v
```
