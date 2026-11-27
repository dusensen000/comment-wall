"use strict";

const $ = selector => document.querySelector(selector);
const canvas = $("#canvas");
const linksLayer = $("#links");
const viewport = $("#viewport");
const auth = $("#auth");

const palette = [
  ["#ebe0ff", "#ffc887"],
  ["#e1fce4", "#9ad4ff"],
  ["#ffe0e7", "#ffe383"],
  ["#ffecd6", "#a5f2ed"],
  ["#cce8ff", "#fca7f4"],
  ["#fff5ce", "#a8dcfc"]
];

const moods = {
  positive: { label: "正面", column: 0 },
  neutral: { label: "中性", column: 1 },
  negative: { label: "负面", column: 2 }
};

const weatherIcons = {
  sunny: "☀️",
  partly_cloudy: "⛅",
  cloudy: "☁️",
  rainy: "🌧️",
  stormy: "⛈️"
};

const paths = {
  add: '<circle cx="12" cy="12" r="8.5"/><path d="M12 8v8m-4-4h8"/>',
  edit: '<path d="M15.2 5.2a2.1 2.1 0 1 1 3 3L8.8 17.6l-4 .9.9-4L15.2 5.2Z"/>',
  trash: '<path d="M4 7h16M9 7V4h6v3M6.5 7l1 13h9l1-13M10 10v7m4-7v7"/>',
  like: '<path d="M20.3 5.9a5 5 0 0 0-7.1 0L12 7.1l-1.2-1.2a5 5 0 0 0-7.1 7.1L12 21l8.3-8a5 5 0 0 0 0-7.1Z"/>',
  move: '<path d="M8 13V5.5a1.5 1.5 0 0 1 3 0V11 3.5a1.5 1.5 0 0 1 3 0V11 5a1.5 1.5 0 0 1 3 0v6-3.5a1.5 1.5 0 0 1 3 0V15c0 4-2.3 6-6.1 6-2.3 0-3.8-.8-5.4-2.5l-5-5.4c-1.3-1.6.7-3.6 2.2-2.3L8 13Z"/>',
  expand: '<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>',
  shrink: '<path d="M4 14h6v6M20 10h-6V4M10 14l-7 7M14 10l7-7"/>',
  collapse: '<path d="M6 15l6-6 6 6"/>',
  unfold: '<path d="M6 9l6 6 6-6"/>'
};

const icon = (name, filled = false) =>
  '<svg aria-hidden="true" viewBox="0 0 24 24" fill="' +
  (filled ? "currentColor" : "none") +
  '" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">' +
  paths[name] +
  "</svg>";

let grouped = false;
let canvasHeight = 850;
let hasRendered = false;
let me = null;
let source = null;
let notes = [];
let preview = [];
let onlineUsers = [];
let mode = "add";
let scale = 1;
let draft = null;
let drag = null;
let registering = false;
let connected = false;
let timer;
let suppressClick = false;
let deleteTarget = null;
let mineSignature = null;
let pointerDownPos = null;
let hoveredNoteId = null;
let draftBeat = null;
let activeDraftNotice = false;

const groupTitles = new Map();
const cards = new Map();
const ghosts = new Map();
const expandedIds = new Set();
const collapsedIds = new Set(loadCollapsed());

function loadCollapsed() {
  try {
    const raw = JSON.parse(localStorage.getItem("wall_collapsed_ids") || "[]");
    return Array.isArray(raw) ? raw : [];
  } catch {
    return [];
  }
}

function saveCollapsed() {
  try {
    localStorage.setItem("wall_collapsed_ids", JSON.stringify([...collapsedIds]));
  } catch {
    /* Ignore storage quota issues. */
  }
}

const clamp = (value, low, high) => Math.min(high, Math.max(low, value));

function el(tag, cls, text) {
  const element = document.createElement(tag);
  if (cls) element.className = cls;
  if (text !== undefined) element.textContent = text;
  return element;
}

function svgEl(tag, attrs = {}) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  return node;
}

function place(node, pos) {
  node.style.left = pos.x + "px";
  node.style.top = pos.y + "px";
}

function tint(element, sentiment, color) {
  element.dataset.mood = sentiment;
  element.style.setProperty("--tape", palette[color][1]);
}

function timeText(seconds) {
  return new Date(seconds * 1000).toLocaleString("sv-SE");
}

function toast(text) {
  $("#message").textContent = text;
  $("#message").hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => {
    $("#message").hidden = true;
  }, 3200);
}

for (const [key, mood] of Object.entries(moods)) {
  const title = el("h2", "group-title");
  title.dataset.mood = key;
  title.hidden = true;
  place(title, { x: 354 + 370 * mood.column, y: 30 });
  canvas.append(title);
  groupTitles.set(key, title);

  const bar = el("span");
  bar.dataset.mood = key;
  $("#mood-bar").append(bar);

  const legend = el("span", "legend-item");
  legend.dataset.mood = key;
  legend.append(el("i"), document.createTextNode(mood.label + " "), el("b", "", "0%"));
  $("#mood-legend").append(legend);
}

function layout() {
  scale = Math.max(0.7, Math.min(viewport.clientWidth / 1748, viewport.clientHeight / 850));
  $("#sheet").style.width = 1748 * scale + "px";
  $("#sheet").style.height = canvasHeight * scale + "px";
  canvas.style.height = canvasHeight + "px";
  canvas.style.transform = "scale(" + scale + ")";
}

new ResizeObserver(layout).observe(viewport);

function overview(totals, total, slotTotals) {
  for (const [key, mood] of Object.entries(moods)) {
    const count = totals[key];
    const share = total ? (100 * count) / total : 0;
    const selector = '[data-mood="' + key + '"]';
    $("#mood-bar " + selector).style.flexGrow = count;
    const legend = $("#mood-legend " + selector);
    legend.querySelector("b").textContent = Number(share.toFixed(1)) + "%";
    legend.title = mood.label + " · " + count + " 条";
    const title = groupTitles.get(key);
    title.hidden = !grouped;
    title.textContent = mood.label + " · " + count;
  }
  const height = grouped ? Math.max(850, 82 + 240 * Math.max(...Object.values(slotTotals))) : 850;
  if (canvasHeight !== height) {
    canvasHeight = height;
    layout();
  }
  $("#organize").setAttribute("aria-pressed", grouped);
  $("#organize-label").textContent = grouped ? "恢复自由布局" : "智能整理";
  $("#organize").title = grouped ? "恢复所有人原来的自由布局" : "按情绪整理共享画布";
  const moveBtn = $('[data-mode="move"]');
  moveBtn.disabled = grouped;
  moveBtn.title = grouped ? "智能整理模式下请先恢复自由布局再拖动" : "拖动模式：拖动自己的便签或鹰小言卡片调整位置";
  if (grouped && mode === "move") setMode("add");
}

function renderWeather(weather, agentStatus = "") {
  const fallback = {
    weather: "partly_cloudy",
    mood_index: 56,
    headline: "多云有风 · 原型热议进行中",
    bulletin: "财务新系统收获点赞，通风、加班风气与内训质量成为墙上焦点。",
    hot_tags: ["财务审批", "通风环境", "内训实战"]
  };
  const data = weather && weather.headline ? weather : fallback;
  $("#weather-icon").textContent = weatherIcons[data.weather] || "⛅";
  $("#weather-headline").textContent = data.headline;
  $("#weather-index").textContent = "情绪指数 " + Number(data.mood_index ?? 60);
  $("#weather-bulletin").textContent = data.bulletin || "";
  $("#weather-bulletin").title = data.bulletin || "";
  const tags = (data.hot_tags || []).map(tag => el("span", "weather-tag", "#" + tag));
  $("#weather-tags").replaceChildren(...tags);

  const thinking = $("#agent-thinking");
  thinking.hidden = !agentStatus;
  thinking.textContent = agentStatus || "";
}

function avatar(user, online = false) {
  if (user.is_bot) {
    const btn = el("button", "bot-trigger");
    btn.type = "button";
    btn.title = "鹰小言（AI 数字同事，点击呼叫）";
    btn.setAttribute("aria-label", "呼叫鹰小言");
    const a = el("span", "avatar bot-avatar" + (online ? " online-dot" : ""));
    a.append(document.createTextNode("✦"), el("span", "bot-tag", "AI"));
    btn.append(a);
    btn.onclick = openAgentDialog;
    return btn;
  }
  const a = el("span", "avatar" + (online ? " online-dot" : ""));
  a.title = user.name;
  a.setAttribute("aria-label", user.name);
  if (!me) {
    const img = el("img");
    img.src = "/assets/avatar-" + ((user.id - 1) % 6) + ".png";
    img.alt = "";
    a.append(img);
  } else {
    a.textContent = Array.from(user.name)[0];
    a.style.background = palette[(user.id - 1) % palette.length][0];
  }
  return a;
}

function linkedGroupFor(noteId) {
  const note = notes.find(n => n.id === noteId);
  if (!note) return new Set();
  const group = new Set();
  const parentId = note.reply_to || note.id;
  for (const item of notes) {
    if (item.id === parentId || (item.kind === "agent" && item.reply_to === parentId)) {
      group.add(item.id);
    }
  }
  return group.size > 1 ? group : new Set();
}

function applyLinkedHighlight() {
  const active = hoveredNoteId ? linkedGroupFor(hoveredNoteId) : new Set();
  for (const [id, card] of cards) {
    card.classList.toggle("linked-focus", active.has(id));
  }
  for (const node of linksLayer.children) {
    const parentId = Number(node.dataset.parent);
    const childId = Number(node.dataset.child);
    node.classList.toggle("active", active.has(parentId) && active.has(childId));
  }
}

function setLinkedHover(noteId) {
  hoveredNoteId = noteId;
  applyLinkedHighlight();
}

function renderLinks() {
  linksLayer.replaceChildren();
  if (grouped) return;
  linksLayer.setAttribute("viewBox", "0 0 1748 " + canvasHeight);
  for (const note of notes) {
    if (!note.reply_to) continue;
    const parentCard = cards.get(note.reply_to);
    const childCard = cards.get(note.id);
    if (!parentCard || !childCard) continue;

    const x1 = (parseFloat(parentCard.style.left) || 0) + (parentCard.offsetWidth || 300) / 2;
    const y1 = (parseFloat(parentCard.style.top) || 0) + (parentCard.offsetHeight || 204) / 2;
    const x2 = (parseFloat(childCard.style.left) || 0) + (childCard.offsetWidth || 300) / 2;
    const y2 = (parseFloat(childCard.style.top) || 0) + (childCard.offsetHeight || 204) / 2;
    const dx = x2 - x1;
    const dy = y2 - y1;
    const curve =
      Math.abs(dx) >= Math.abs(dy)
        ? `M ${x1} ${y1} C ${x1 + dx * 0.5} ${y1}, ${x2 - dx * 0.5} ${y2}, ${x2} ${y2}`
        : `M ${x1} ${y1} C ${x1} ${y1 + dy * 0.5}, ${x2} ${y2 - dy * 0.5}, ${x2} ${y2}`;

    const attrs = { "data-parent": note.reply_to, "data-child": note.id };
    linksLayer.append(
      svgEl("path", { class: "link-path", d: curve, ...attrs }),
      svgEl("circle", { class: "link-dot", cx: x1, cy: y1, r: 4, ...attrs }),
      svgEl("circle", { class: "link-dot", cx: x2, cy: y2, r: 4, ...attrs })
    );
  }
  applyLinkedHighlight();
}

function focusNote(targetId) {
  const card = cards.get(targetId);
  if (!card) return;
  card.scrollIntoView({ behavior: "smooth", block: "center", inline: "center" });
  card.focus({ preventScroll: true });
  card.classList.remove("locate-pulse");
  void card.offsetWidth;
  card.classList.add("locate-pulse");
  setLinkedHover(targetId);
  setTimeout(() => {
    card.classList.remove("locate-pulse");
  }, 1600);
}

function syncCardState(card, note) {
  const isAgent = note.kind === "agent" || !!note.is_bot;
  const isExpanded = expandedIds.has(note.id);
  const isCollapsed = isAgent && !isExpanded && collapsedIds.has(note.id);

  // Measure overflow in default size before applying expanded/collapsed classes.
  card.classList.remove("expanded", "collapsed");
  const bodyEl = card.querySelector(".note-text");
  const hasOverflow = bodyEl.scrollHeight > bodyEl.clientHeight + 2;
  card.classList.toggle("has-overflow", hasOverflow);

  card.classList.toggle("expanded", isExpanded);
  card.classList.toggle("collapsed", isCollapsed);

  const expandBtn = card.querySelector(".toggle-expand");
  if (expandBtn) {
    expandBtn.innerHTML = icon(isExpanded ? "shrink" : "expand");
    expandBtn.title = isExpanded ? "收起卡片" : "展开全文";
    expandBtn.setAttribute("aria-label", expandBtn.title);
    expandBtn.setAttribute("aria-pressed", isExpanded);
  }

  const collapseBtn = card.querySelector(".toggle-collapse");
  if (collapseBtn) {
    collapseBtn.innerHTML = icon(isCollapsed ? "unfold" : "collapse");
    collapseBtn.title = isCollapsed ? "展开鹰小言回复" : "折叠鹰小言回复";
    collapseBtn.setAttribute("aria-label", collapseBtn.title);
    collapseBtn.setAttribute("aria-pressed", isCollapsed);
  }
}

function render(wall, online, organized = false, engine = null, revision = null, weather = null, agentStatus = "", drafts = []) {
  const feedbackNotes = wall.filter(n => n.kind !== "agent");
  const waiting = feedbackNotes.filter(n => n.classifier !== revision);
  const failed = waiting.filter(n => n.attempts >= 3).length;
  const pending = waiting.length - failed;
  const status = $("#analysis-status");
  const details = [];
  if (engine && pending) details.push(pending + " 条待分析");
  if (engine && failed) details.push(failed + " 条使用初判");
  status.textContent = me ? details.join(" · ") || engine || "本地规则模式" : "";
  status.title = engine
    ? "最终分类由 " + engine + " 完成，等待期间显示初判"
    : "未配置模型服务时，新评论使用规则初判";

  if (organized && drag) {
    drag.card.classList.remove("dragging");
    drag = null;
  }
  if (draft && grouped !== organized && !organized) {
    draft.style.top = Math.min(draft.offsetTop, 628) + "px";
  }
  if (me && hasRendered && grouped !== organized) {
    toast(organized ? "画布已切换为智能整理视图" : "画布已恢复自由布局");
  }
  grouped = organized;
  if (me) hasRendered = true;

  const byId = new Map(wall.map(n => [n.id, n]));
  const totals = { positive: 0, neutral: 0, negative: 0 };
  const columns = { positive: [], neutral: [], negative: [] };
  const repliesByParent = new Map();
  const standaloneAgents = [];

  for (const note of wall) {
    if (note.kind === "agent") {
      if (note.reply_to && byId.has(note.reply_to) && byId.get(note.reply_to).kind !== "agent") {
        const list = repliesByParent.get(note.reply_to) || [];
        list.push(note);
        repliesByParent.set(note.reply_to, list);
      } else {
        standaloneAgents.push(note);
      }
      continue;
    }
    const bucket = note.sentiment ?? "neutral";
    totals[bucket]++;
    columns[bucket].push(note);
  }

  // Place each targeted AI reply directly beneath its parent note in the same sentiment column.
  const orderedColumns = { positive: [], neutral: [], negative: [] };
  for (const key of Object.keys(moods)) {
    for (const parent of columns[key]) {
      orderedColumns[key].push(parent);
      const children = repliesByParent.get(parent.id);
      if (children) orderedColumns[key].push(...children);
    }
  }
  orderedColumns.neutral.push(...standaloneAgents);

  const slotTotals = {
    positive: orderedColumns.positive.length,
    neutral: orderedColumns.neutral.length,
    negative: orderedColumns.negative.length
  };
  const groupedPositions = new Map();
  for (const [key, mood] of Object.entries(moods)) {
    orderedColumns[key].forEach((item, idx) => {
      groupedPositions.set(item.id, { x: 354 + 370 * mood.column, y: 90 + 240 * idx });
    });
  }

  overview(totals, feedbackNotes.length, slotTotals);
  renderWeather(weather, agentStatus);

  notes = wall;
  const humanOnline = online.filter(u => !u.is_bot);
  onlineUsers = humanOnline;
  $("#count").textContent = feedbackNotes.length;

  const activeIds = new Set(notes.map(note => note.id));
  for (const [id, card] of cards) {
    if (activeIds.has(id)) continue;
    if (drag?.id === id) drag = null;
    card.remove();
    cards.delete(id);
    expandedIds.delete(id);
    if (hoveredNoteId === id) hoveredNoteId = null;
    if (draft?.dataset.noteId === String(id)) {
      closeDraft();
      toast("这张便签已被删除");
    }
  }
  if (deleteTarget && !activeIds.has(deleteTarget.id)) $("#delete-dialog").close();
  if ($("#my-notes").open) renderMine();

  const scopeBtn = $("#scope");
  scopeBtn.textContent = me ? humanOnline.length + " 人在线" : "原型预览";
  scopeBtn.title = me && humanOnline.length ? "在线成员：" + humanOnline.map(u => u.name).join("、") : "原型预览";
  $("#online").replaceChildren(...online.map(user => avatar(user, !!me)));
  $("#empty").hidden = !me || !!notes.length || !!draft || !connected;

  const draggedChildIds = new Set((drag?.children || []).map(c => c.id));

  for (const note of notes) {
    const sentiment = note.sentiment ?? "neutral";
    const isAgent = note.kind === "agent" || !!note.is_bot;
    const position = grouped ? groupedPositions.get(note.id) || note : note;

    let card = cards.get(note.id);
    if (!card) {
      card = el("article", "note" + (isAgent ? " agent-note" : ""));
      card.tabIndex = 0;
      card.dataset.id = note.id;

      const text = el("p", "note-text");
      const meta = el("div", "meta");
      const by = el("div", "byline");
      const authorRow = el("div", "author-row");
      authorRow.append(el("span", "author", note.name));
      if (isAgent) authorRow.append(el("span", "agent-pill", "AI 同事"));
      by.append(authorRow, el("time", "time", timeText(note.created)));

      const cardAvatar = isAgent
        ? el("span", "avatar bot-avatar", "✦")
        : avatar({ id: note.owner, name: note.name });
      meta.append(cardAvatar, by, el("button", "heart"));
      card.append(text, meta);

      const actions = el("div", "card-actions");
      if (isAgent) {
        const collapseBtn = el("button", "card-action toggle-collapse");
        collapseBtn.type = "button";
        actions.append(collapseBtn);
      }

      const expandBtn = el("button", "card-action toggle-expand");
      expandBtn.type = "button";
      actions.append(expandBtn);

      if (me?.id === note.owner) {
        const editBtn = el("button", "card-action edit-note");
        editBtn.type = "button";
        editBtn.title = "编辑便签";
        editBtn.setAttribute("aria-label", "编辑便签");
        editBtn.innerHTML = icon("edit");

        const removeBtn = el("button", "card-action remove-note");
        removeBtn.type = "button";
        removeBtn.title = "删除便签";
        removeBtn.setAttribute("aria-label", "删除便签");
        removeBtn.innerHTML = icon("trash");

        actions.append(editBtn, removeBtn);
      }
      card.append(actions);

      card.onpointerenter = () => setLinkedHover(note.id);
      card.onpointerleave = () => {
        if (hoveredNoteId === note.id) setLinkedHover(null);
      };
      card.onfocusin = () => setLinkedHover(note.id);
      card.onfocusout = e => {
        if (!card.contains(e.relatedTarget) && hoveredNoteId === note.id) setLinkedHover(null);
      };

      tint(card, sentiment, note.color);
      place(card, position);
      canvas.append(card);
      cards.set(note.id, card);
    } else {
      tint(card, sentiment, note.color);
      if (drag?.id !== note.id && !draggedChildIds.has(note.id)) place(card, position);
    }

    if (isAgent && note.reply_to) {
      let refBtn = card.querySelector(".reply-ref");
      if (!refBtn) {
        refBtn = el("button", "reply-ref");
        refBtn.type = "button";
        card.prepend(refBtn);
      }
      const parent = byId.get(note.reply_to);
      if (parent) {
        refBtn.disabled = false;
        refBtn.dataset.target = String(parent.id);
        refBtn.textContent = "↪ 回复 " + parent.name + "：「" + parent.body + "」";
        refBtn.title = "点击定位原便签：" + parent.body;
      } else {
        refBtn.disabled = true;
        delete refBtn.dataset.target;
        refBtn.textContent = "↪ 原便签已删除";
        refBtn.title = "原便签已被作者删除";
      }
    }

    card.classList.toggle("owned", me?.id === note.owner);
    card.classList.toggle("movable", me?.id === note.owner || isAgent);
    card.title = me
      ? isAgent
        ? "驻墙数字同事 · 鹰小言（可在拖动模式移动，或点击折叠/展开）"
        : note.classifier
          ? "情绪识别 · " + note.classifier.split(":")[0]
          : "情绪初判 · 本地规则"
      : "";
    card.setAttribute("aria-label", isAgent ? "鹰小言的 AI 回应便签" : note.name + "的" + moods[sentiment].label + "便签");
    card.style.setProperty("--rot", grouped ? "0deg" : [8, -9, 9, -10, -8, 9, -9, 8][(note.id - 1) % 8] + "deg");

    const body = card.querySelector(".note-text");
    if (body.textContent !== note.body) body.textContent = note.body;

    const heart = card.querySelector(".heart");
    heart.innerHTML = icon("like", !!note.liked) + "<span>" + Number(note.likes) + "</span>";
    heart.setAttribute("aria-label", note.liked ? "取消点赞" : "点赞");
    heart.setAttribute("aria-pressed", !!note.liked);

    syncCardState(card, note);
  }

  renderLinks();
  renderGhosts(drafts);
}

function renderGhosts(drafts) {
  const activeGhosts = grouped ? [] : drafts;
  const activeIds = new Set(activeGhosts.map(d => d.user_id));
  for (const [uid, node] of ghosts) {
    if (!activeIds.has(uid)) {
      node.remove();
      ghosts.delete(uid);
    }
  }
  for (const d of activeGhosts) {
    let node = ghosts.get(d.user_id);
    if (!node) {
      node = el("div", "ghost-draft");
      node.setAttribute("aria-hidden", "true");
      const label = el("div", "ghost-label");
      label.append(avatar({ id: d.user_id, name: d.name }, true), el("span", "", d.name + " 正在写一条建议…"));
      node.append(label, el("span", "ghost-hint", "草稿占位中，可避开此区域贴便签"));
      canvas.append(node);
      ghosts.set(d.user_id, node);
    }
    node.style.setProperty("--tape", palette[d.color ?? 0][1]);
    place(node, { x: d.x, y: d.y });
  }
}

function clearWall() {
  $("#my-notes").close();
  $("#delete-dialog").close();
  $("#agent-dialog").close();
  deleteTarget = null;
  mineSignature = null;
  hoveredNoteId = null;
  expandedIds.clear();
  linksLayer.replaceChildren();
  for (const card of cards.values()) card.remove();
  cards.clear();
  for (const node of ghosts.values()) node.remove();
  ghosts.clear();
  closeDraft(false);
}

async function api(path, method = "GET", data) {
  const res = await fetch("/api/" + path, {
    method,
    headers: data ? { "Content-Type": "application/json" } : {},
    body: data ? JSON.stringify(data) : undefined,
    cache: "no-store"
  });
  if (!res.ok) {
    const error = await res.json().catch(() => ({}));
    const msg = typeof error.detail === "string" ? error.detail : "请检查输入内容";
    if (res.status === 401 && me) guest();
    throw Error(msg);
  }
  return res.json();
}

function guest() {
  source?.close();
  source = null;
  me = null;
  connected = false;
  hasRendered = false;
  drag = null;
  clearWall();
  $("#signin").hidden = false;
  $("#mine").hidden = true;
  $("#account").textContent = "↪";
  $("#account").title = "登录";
  $("#account").setAttribute("aria-label", "登录");
  $("#status").textContent = "";
  const authors = new Map(preview.map(n => [n.owner, { id: n.owner, name: n.name }]));
  render(preview, [{ id: 0, name: "鹰小言", is_bot: true }, ...authors.values()]);
}

function enter(user) {
  source?.close();
  clearWall();
  me = user;
  connected = false;
  hasRendered = false;
  $("#signin").hidden = true;
  $("#mine").hidden = false;
  $("#account").replaceChildren(avatar(user, true));
  $("#account").title = user.name;
  $("#account").setAttribute("aria-label", "账号 " + user.name);
  $("#status").textContent = "正在连接…";
  render([], []);

  const stream = new EventSource("/api/events");
  source = stream;
  stream.onmessage = e => {
    const state = JSON.parse(e.data);
    connected = true;
    render(
      state.notes,
      state.online,
      state.grouped,
      state.engine,
      state.revision,
      state.weather,
      state.agent_status,
      state.drafts || []
    );
    const last = Math.max(0, ...state.notes.map(n => n.updated));
    $("#status").textContent = last ? "☁ " + timeText(last) + " 已保存" : "☁ 已同步";
  };
  stream.onerror = async () => {
    if (source !== stream) return;
    connected = false;
    $("#status").textContent = "连接中断，正在重连…";
    try {
      await api("me");
    } catch {
      /* Retry is handled by EventSource. */
    }
  };
  stream.addEventListener("expired", () => {
    guest();
    toast("登录已过期，请重新登录");
  });
}

function authMode(create) {
  registering = create;
  $("#auth-title").textContent = create ? "注册账号" : "登录评论墙";
  $("#auth-submit").textContent = create ? "注册并进入" : "登录";
  $("#switch").textContent = create ? "已有账号？登录" : "没有账号？注册";
  $("#credentials").password.autocomplete = create ? "new-password" : "current-password";
  $(".error").textContent = "";
}

function openAuth() {
  authMode(false);
  auth.showModal();
  $("#credentials").elements.name.focus();
}

function ready() {
  if (!me) {
    openAuth();
    return false;
  }
  if (!connected) {
    toast("正在连接评论墙，请稍候");
    return false;
  }
  return true;
}

function openAgentDialog() {
  if (!ready()) return;
  $("#agent-dialog").showModal();
  $("#agent-input").focus();
}

$("#signin").onclick = openAuth;
$("#switch").onclick = () => authMode(!registering);
for (const close of document.querySelectorAll(".close")) {
  close.onclick = () => close.closest("dialog").close();
}

$("#scope").onclick = () => {
  if (!me) return openAuth();
  toast(onlineUsers.length ? "当前在线：" + onlineUsers.map(u => u.name).join("、") + "（鹰小言全天候值守）" : "暂无在线成员");
};

$("#account").onclick = () => {
  if (!me) return openAuth();
  $("#profile-name").textContent = me.name;
  $("#profile").showModal();
};

$("#logout").onclick = async () => {
  try {
    await api("logout", "POST");
    $("#profile").close();
    guest();
  } catch (e) {
    toast(e.message);
  }
};

$("#credentials").onsubmit = async e => {
  e.preventDefault();
  const form = e.target;
  $("#auth-submit").disabled = true;
  try {
    const user = await api(registering ? "register" : "login", "POST", Object.fromEntries(new FormData(form)));
    auth.close();
    form.reset();
    enter(user);
  } catch (err) {
    $(".error").textContent = err.message;
  } finally {
    $("#auth-submit").disabled = false;
  }
};

$("#summon-agent").onclick = openAgentDialog;
$("#agent-cancel").onclick = () => $("#agent-dialog").close();
for (const chip of document.querySelectorAll(".chip")) {
  chip.onclick = () => {
    $("#agent-input").value = chip.dataset.prompt;
    $("#agent-input").focus();
  };
}

$("#agent-form").onsubmit = async e => {
  e.preventDefault();
  const input = $("#agent-input");
  if (!input.value.trim()) {
    input.focus();
    return;
  }
  $("#agent-send").disabled = true;
  try {
    await api("agent/summon", "POST", { prompt: input.value.trim() });
    input.value = "";
    $("#agent-dialog").close();
    toast("已呼叫鹰小言，正在画布生成回应便签…");
  } catch (err) {
    toast(err.message);
  } finally {
    $("#agent-send").disabled = false;
  }
};

$("#refresh-weather").onclick = async () => {
  if (!ready()) return;
  $("#refresh-weather").disabled = true;
  try {
    await api("agent/weather", "POST");
    toast("正在生成最新情绪气象播报…");
  } catch (err) {
    toast(err.message);
  } finally {
    $("#refresh-weather").disabled = false;
  }
};

function setMode(value) {
  mode = value;
  canvas.classList.toggle("move", mode === "move");
  canvas.classList.toggle("like-mode", mode === "like");
  for (const b of document.querySelectorAll("[data-mode]")) {
    b.setAttribute("aria-pressed", b.dataset.mode === mode);
  }
}

for (const b of document.querySelectorAll("[data-mode]")) {
  b.innerHTML = icon(b.dataset.mode);
  b.onclick = () => {
    if (!ready()) return;
    setMode(b.dataset.mode);
    toast({
      add: "新增模式：点击空白处发表建议（输入 @ 可快捷召唤鹰小言），点击自己便签可编辑",
      like: "点赞模式：点击任意便签即可点赞或取消点赞",
      move: "拖动模式：按住并拖动自己的便签或鹰小言卡片调整位置"
    }[mode]);
  };
}
setMode("add");

function askDelete(note) {
  deleteTarget = { id: note.id, version: note.version };
  $("#delete-preview").textContent = note.body;
  $("#delete-dialog").showModal();
  $("#keep-note").focus();
}

$("#keep-note").onclick = () => $("#delete-dialog").close();
$("#delete-dialog").onclose = () => {
  deleteTarget = null;
};

$("#delete-note").onclick = async () => {
  const target = deleteTarget;
  if (!target) return;
  $("#delete-note").disabled = true;
  try {
    await api("notes/" + target.id + "?version=" + target.version, "DELETE");
    $("#delete-dialog").close();
    toast("便签已删除");
  } catch (err) {
    $("#delete-dialog").close();
    toast(err.message);
  } finally {
    $("#delete-note").disabled = false;
  }
};

function renderMine() {
  const mine = notes.filter(n => n.owner === me?.id).reverse();
  const signature = JSON.stringify(mine.map(n => [n.id, n.version]));
  if (signature === mineSignature) return;
  mineSignature = signature;

  const list = $("#mine-list");
  list.replaceChildren();
  if (!mine.length) {
    list.append(el("p", "", "还没有便签。点击画布空白处可以发表第一条。"));
    return;
  }
  for (const note of mine) {
    const item = el("div", "mine-item");
    const body = el("p", "", note.body);
    const locate = el("button", "locate", "定位");
    const remove = el("button", "delete-link", "删除");
    locate.onclick = () => {
      $("#my-notes").close();
      focusNote(note.id);
    };
    remove.onclick = () => askDelete(note);
    item.append(body, locate, remove);
    list.append(item);
  }
}

$("#mine").onclick = () => {
  if (!ready()) return;
  renderMine();
  $("#my-notes").showModal();
};

$("#organize").onclick = async () => {
  if (!ready()) return;
  $("#organize").disabled = true;
  try {
    await api("layout", "PUT", { grouped: !grouped });
  } catch (err) {
    toast(err.message);
  } finally {
    $("#organize").disabled = false;
  }
};

function closeDraft(notify = true) {
  clearInterval(draftBeat);
  draftBeat = null;
  if (activeDraftNotice) {
    activeDraftNotice = false;
    if (notify && me) api("draft", "PUT", { active: false }).catch(() => {});
  }
  draft?.remove();
  draft = null;
  $("#empty").hidden = !me || !!notes.length || !connected;
}

function mapGroupedY(y) {
  if (y <= 628) return y;
  const maxGroupedY = Math.max(628, canvasHeight - 222);
  if (maxGroupedY <= 24) return 628;
  return Math.round(24 + ((y - 24) * (628 - 24)) / (maxGroupedY - 24));
}

function editor(pos, note) {
  if (draft) {
    draft.querySelector("textarea").focus();
    return;
  }
  const form = el("form", "editor");
  draft = form;
  if (note) form.dataset.noteId = note.id;
  place(form, pos);

  const color = note?.color ?? Math.floor(Math.random() * palette.length);
  tint(form, note?.sentiment ?? "neutral", color);

  if (!note) {
    const draftPos = { x: pos.x, y: clamp(mapGroupedY(pos.y), 24, 628), color };
    activeDraftNotice = true;
    const pingDraft = () => api("draft", "PUT", { active: true, ...draftPos }).catch(() => {});
    pingDraft();
    clearInterval(draftBeat);
    draftBeat = setInterval(pingDraft, 15000);
  }

  const input = el("textarea");
  input.maxLength = 500;
  input.required = true;
  input.value = note?.body ?? "";
  input.setAttribute("aria-label", "评论内容");
  input.placeholder = "写下你的想法…（输入 @ 可快捷选择鹰小言）";

  const mentionMenu = el("div", "mention-menu");
  mentionMenu.hidden = true;
  const mentionBtn = el("button", "mention-item");
  mentionBtn.type = "button";
  mentionBtn.append(
    el("span", "mention-badge", "✦"),
    el("span", "", "鹰小言"),
    el("small", "", "AI 同事 · Enter 补全")
  );
  mentionMenu.append(mentionBtn);

  const actions = el("div", "editor-actions");
  const counter = el("small");
  const cancel = el("button", "", "取消");
  const save = el("button", "primary", note ? "保存" : "发表");
  cancel.type = "button";
  cancel.onclick = closeDraft;

  function findMention() {
    const caret = input.selectionStart ?? input.value.length;
    const before = input.value.slice(0, caret);
    const match = before.match(/@([^\s@]{0,12})$/);
    if (!match) return null;
    const query = match[1].toLowerCase();
    if (query === "鹰小言") return null;
    const hit = !query || "鹰小言".includes(query) || "小言".includes(query) || "yingxiaoyan".startsWith(query);
    return hit ? { start: caret - match[0].length, end: caret } : null;
  }

  function refreshMention() {
    mentionMenu.hidden = !findMention();
  }

  function applyMention() {
    const match = findMention();
    if (!match) return false;
    const insertion = "@鹰小言 ";
    input.value = input.value.slice(0, match.start) + insertion + input.value.slice(match.end);
    const nextPos = match.start + insertion.length;
    input.focus();
    input.setSelectionRange(nextPos, nextPos);
    mentionMenu.hidden = true;
    counter.textContent = input.value.length + "/500";
    return true;
  }

  mentionBtn.onmousedown = e => {
    e.preventDefault();
    applyMention();
  };

  input.oninput = () => {
    counter.textContent = input.value.length + "/500";
    refreshMention();
  };
  input.onclick = refreshMention;
  input.onkeyup = e => {
    if (e.key !== "Escape") refreshMention();
  };
  input.oninput();

  actions.append(counter, cancel, save);
  form.append(el("strong", "", note ? "编辑便签" : "发表建议"), input, mentionMenu, actions);
  canvas.append(form);
  $("#empty").hidden = true;
  input.focus();

  form.onsubmit = async e => {
    e.preventDefault();
    if (!input.value.trim()) {
      input.focus();
      return;
    }
    save.disabled = true;
    try {
      if (note) {
        await api("notes/" + note.id, "PATCH", { body: input.value, version: note.version });
        closeDraft(false);
      } else {
        await api("notes", "POST", { x: pos.x, y: clamp(mapGroupedY(pos.y), 24, 628), body: input.value, color });
        closeDraft(false);
      }
    } catch (err) {
      toast(err.message);
    } finally {
      save.disabled = false;
    }
  };

  input.onkeydown = e => {
    if (!mentionMenu.hidden) {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        mentionMenu.hidden = true;
        return;
      }
      if ((e.key === "Enter" && !e.ctrlKey && !e.metaKey) || e.key === "Tab") {
        e.preventDefault();
        applyMention();
        return;
      }
    }
    if (e.key === "Escape") closeDraft();
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") form.requestSubmit();
  };
}

async function toggleLike(note) {
  try {
    await api("notes/" + note.id + "/like", "PUT", { liked: !note.liked });
  } catch (err) {
    toast(err.message);
  }
}

viewport.addEventListener("pointerdown", e => {
  pointerDownPos = { x: e.clientX, y: e.clientY };
});

async function activate(e) {
  if (suppressClick || e.target.closest(".editor")) return;
  if (e.type === "click" && pointerDownPos) {
    const moved = Math.hypot(e.clientX - pointerDownPos.x, e.clientY - pointerDownPos.y);
    pointerDownPos = null;
    if (moved > 5) return;
  }
  if (!ready()) return;

  const card = e.target.closest(".note");
  if (card) {
    const n = notes.find(v => v.id === Number(card.dataset.id));
    if (!n) return;
    if (e.target.closest(".toggle-expand")) {
      if (expandedIds.has(n.id)) {
        expandedIds.delete(n.id);
      } else {
        expandedIds.add(n.id);
        collapsedIds.delete(n.id);
        saveCollapsed();
      }
      syncCardState(card, n);
      renderLinks();
      return;
    }
    if (e.target.closest(".toggle-collapse")) {
      if (collapsedIds.has(n.id)) {
        collapsedIds.delete(n.id);
      } else {
        collapsedIds.add(n.id);
        expandedIds.delete(n.id);
      }
      saveCollapsed();
      syncCardState(card, n);
      renderLinks();
      return;
    }
    const refBtn = e.target.closest(".reply-ref");
    if (refBtn) {
      if (refBtn.dataset.target) focusNote(Number(refBtn.dataset.target));
      return;
    }
    if (e.target.closest(".remove-note")) {
      askDelete(n);
      return;
    }
    if (e.target.closest(".edit-note")) {
      editor({ x: card.offsetLeft, y: card.offsetTop }, n);
      return;
    }
    if (e.target.closest(".heart")) {
      await toggleLike(n);
      return;
    }
    if (mode === "like") {
      await toggleLike(n);
    } else if (mode === "add") {
      if (n.owner === me.id) {
        if (window.getSelection()?.toString().trim()) return;
        editor({ x: card.offsetLeft, y: card.offsetTop }, n);
      } else {
        toast(n.kind === "agent" ? "鹰小言的回应便签可点赞、折叠或在拖动模式移动" : "他人的便签仅支持阅读与点赞");
      }
    } else if (mode === "move" && n.owner !== me.id && n.kind !== "agent") {
      toast("只能移动自己的便签或鹰小言卡片");
    }
  } else if (mode === "add") {
    const rect = canvas.getBoundingClientRect();
    editor({
      x: clamp((e.clientX - rect.left) / scale - 30, 18, 1430),
      y: clamp((e.clientY - rect.top) / scale - 24, 24, canvasHeight - 222)
    });
  } else if (mode === "like") {
    toast("点击任意便签即可点赞或取消点赞");
  }
}

viewport.onclick = activate;
canvas.onkeydown = e => {
  if (e.target.matches("article") && e.key === "Enter") activate(e);
};

// Serialize live position writes so an older sample can never arrive after the drop.
async function flushMove(d) {
  if (d.sending) return;
  d.sending = true;
  try {
    while ((d.pending || (d.ended && !d.sentFinal)) && drag === d) {
      const pos = d.pending || d.lastPos;
      d.pending = null;
      const isFinal = !!d.ended;
      await api("notes/" + d.id + "/position", "PUT", { ...pos, final: isFinal });
      if (isFinal) d.sentFinal = true;
      else await new Promise(resolve => setTimeout(resolve, 90));
    }
  } catch (err) {
    toast(err.message);
    d.ended = true;
    const saved = notes.find(n => n.id === d.id);
    if (saved) place(d.card, saved);
    for (const child of d.children || []) {
      const savedChild = notes.find(n => n.id === child.id);
      if (savedChild) place(child.card, savedChild);
    }
    renderLinks();
  } finally {
    d.sending = false;
    if (d.ended && drag === d) {
      d.card.classList.remove("dragging");
      drag = null;
    }
  }
}

canvas.onpointerdown = e => {
  const card = e.target.closest(".movable");
  if (!connected || mode !== "move" || !card || e.target.closest("button") || drag || e.button !== 0) return;
  const n = notes.find(item => item.id === Number(card.dataset.id));
  if (!n) return;
  const children = notes
    .filter(item => item.kind === "agent" && item.reply_to === n.id)
    .map(item => ({ id: item.id, card: cards.get(item.id), x: item.x, y: item.y }))
    .filter(item => item.card);
  drag = {
    id: n.id,
    pointer: e.pointerId,
    card,
    startX: e.clientX,
    startY: e.clientY,
    x: n.x,
    y: n.y,
    children,
    lastPos: { x: n.x, y: n.y },
    sentFinal: false
  };
  card.setPointerCapture(e.pointerId);
  card.classList.add("dragging");
};

function sample(e, d) {
  const pos = {
    x: clamp(d.x + (e.clientX - d.startX) / scale, 18, 1430),
    y: clamp(d.y + (e.clientY - d.startY) / scale, 24, 628)
  };
  const dx = pos.x - d.x;
  const dy = pos.y - d.y;
  d.lastPos = pos;
  d.pending = pos;
  place(d.card, pos);
  for (const child of d.children || []) {
    place(child.card, {
      x: clamp(child.x + dx, 18, 1430),
      y: clamp(child.y + dy, 24, 628)
    });
  }
  renderLinks();
  flushMove(d);
}

canvas.onpointermove = e => {
  if (drag && e.pointerId === drag.pointer && !drag.ended) sample(e, drag);
};

function endDrag(e) {
  const d = drag;
  if (!d || e.pointerId !== d.pointer || d.ended) return;
  d.ended = true;
  suppressClick = true;
  setTimeout(() => {
    suppressClick = false;
  }, 0);
  if (e.type === "pointerup") {
    sample(e, d);
  } else {
    d.pending = d.lastPos;
    flushMove(d);
  }
}

canvas.onpointerup = endDrag;
canvas.onpointercancel = endDrag;
window.addEventListener("pagehide", () => {
  if (activeDraftNotice && me) {
    fetch("/api/draft", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ active: false }),
      keepalive: true
    }).catch(() => {});
  }
  source?.close();
});

(async () => {
  preview = await fetch("/preview.json").then(r => r.json());
  try {
    enter(await api("me"));
  } catch {
    guest();
  }
})();
