"use strict";

const ROLE_NAMES = { defuser: "拆彈手", expert: "專家", spectator: "觀眾" };
const MODULE_NAMES = { wires: "線路模組", button: "封包按鈕", portlock: "連接埠鎖" };
const MODULE_HINTS = {
  wires: "先報線的顏色（由上到下），等專家說剪第幾條。",
  button: "先報按鈕顏色和文字，等專家說「按一下」或「按住」。按住後再報燈條顏色。",
  portlock: "先報螢幕上的協定名稱（例如 SSH），等專家給 4 位密碼。",
};
const DIFFICULTIES = { low: { modules: 1, time: 300 }, medium: { modules: 2, time: 180 }, high: { modules: 3, time: 120 } };
const SHORTCUTS = [["目錄", "目錄"], ["✂️ 剪線", "剪線"], ["🔘 按鈕", "按鈕"], ["🔒 連接埠鎖（密碼）", "連接埠鎖"]];

const LATCH_OFF = "🔒 幫我按住（方便打字）";
const LATCH_ON = "🔓 放開";

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};

const app = {
  ws: null,
  ready: false,
  queue: [],
  heartbeat: null,
  role: "expert",
  me: null,
  lobby: null,
  bomb: null,
  state: null,
  stateAt: 0,
  cut: [],
  solved: [],
  held: {},
  context: null,
  pressing: null,
  touching: false,
  redraw: false,
  celebrated: {},
};

function send(type, payload, room) {
  const message = JSON.stringify({ type, room: room === undefined ? (app.me ? app.me.code : null) : room, payload: payload || {} });
  if (app.ready) app.ws.send(message);
  else {
    app.queue.push(message);
    connect();
  }
}

function connect() {
  if (app.ws && app.ws.readyState <= 1) return;
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(scheme + "://" + location.host + "/ws");
  app.ws = ws;
  setConn("connecting");
  ws.onopen = () => {
    app.ready = true;
    setConn("on");
    while (app.queue.length) ws.send(app.queue.shift());
    clearInterval(app.heartbeat);
    app.heartbeat = setInterval(() => send("PING"), 20000);
  };
  ws.onmessage = (event) => {
    let message;
    try { message = JSON.parse(event.data); } catch (e) { return; }
    handle(message);
  };
  ws.onclose = () => {
    app.ready = false;
    clearInterval(app.heartbeat);
    setConn("off");
    if (app.me) {
      toast("和伺服器的連線中斷了，請重新加入房間");
      app.me = null;
      show("home");
      $("overlay").classList.add("hidden");
    }
  };
}

// 離開房間後直接重新建立連線
function reconnect() {
  const old = app.ws;
  if (old) {
    old.onopen = old.onmessage = old.onclose = null;
    old.close();
  }
  app.ws = null;
  app.ready = false;
  clearInterval(app.heartbeat);
  connect();
}

function setConn(mode) {
  const box = $("conn");
  box.className = "conn " + (mode === "on" ? "on" : mode === "off" ? "off" : "");
  $("conn-text").textContent = mode === "on" ? "已連線" : mode === "off" ? "已斷線" : "連線中";
}

function toast(text, info) {
  const box = $("toast");
  box.textContent = text;
  box.className = "toast" + (info ? " info" : "");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => box.classList.add("hidden"), 3500);
}

function show(view) {
  for (const name of ["home", "lobby", "game"]) $("view-" + name).classList.toggle("hidden", name !== view);
  $("talk").classList.toggle("hidden", view === "home");
  document.body.classList.toggle("has-talk", view !== "home");
}

function handle(message) {
  const p = message.payload || {};
  switch (message.type) {
    case "PONG":
      break;
    case "JOIN_OK":
      app.me = { name: p.name, role: p.role, code: p.code, owner: p.owner };
      localStorage.setItem("defuse-name", p.name);
      history.replaceState(null, "", "?code=" + p.code);
      clearTalk();
      resetRoomView();
      break;
    case "ROLE_OK":
      if (app.me) app.me.role = p.role;
      break;
    case "LOBBY":
      onLobby(p);
      break;
    case "BOMB":
      app.bomb = p;
      app.held = {};
      renderBomb();
      break;
    case "STATE":
      onState(p);
      break;
    case "MANUAL":
      onManual(p);
      break;
    case "CHAT":
      onChat(p);
      break;
    case "ROOM_INFO":
      $("home-counts").textContent = "房間 " + p.code + " 目前人數：" + countsText(p.counts, p.limits);
      break;
    case "KICKED":
      app.me = null;
      app.lobby = null;
      app.lastLobbyState = null;
      history.replaceState(null, "", location.pathname);
      $("overlay").classList.add("hidden");
      show("home");
      toast(p.message);
      break;
    case "QUERY_LOG":
      feed("<span class='who'>" + esc(p.name) + "</span> 查「" + esc(p.query) + "」→ " + esc(p.title || p.kind));
      break;
    case "BUTTON_HELD":
      app.held[p.module] = p.strip;
      // rebuilding the button under a finger can lose the touch release event
      if (app.pressing === p.module) showStrip(p.strip);
      else renderBomb();
      break;
    case "BUTTON_RELEASED":
      delete app.held[p.module];
      renderBomb();
      break;
    case "ACTION_RESULT":
      toast(p.message, p.ok);
      if (!p.ok) shake();
      break;
    case "ACTION_LOG":
      feed(esc(p.message), p.ok ? "ok" : "bad");
      if (!p.ok) shake();
      break;
    case "GAME_OVER":
      onGameOver(p);
      break;
    case "ERROR":
      if (p.code === "RATE_LIMITED" && app.lastTalk && !$("talk-input").value) $("talk-input").value = app.lastTalk;
      toast(p.message || p.code);
      break;
  }
}

function esc(text) {
  return String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" })[c]);
}

function resetRoomView() {
  app.lastLobbyState = null;
  app.bomb = null;
  app.state = null;
  $("chat").innerHTML = "";
  $("feed").innerHTML = "";
  $("overlay").classList.add("hidden");
}

function newGame() {
  $("chat").innerHTML = "";
  $("feed").innerHTML = "";
  if ($("talk-log").children.length) $("talk-log").appendChild(el("div", "talk-divider", "遊戲開始"));
  app.locked = false;
  app.codes = {};
  app.celebrated = {};
  app.held = {};
  app.context = null;
  app.pressing = null;
  app.touching = false;
}

function onLobby(p) {
  const previous = app.lastLobbyState;
  app.lastLobbyState = p.state;
  app.lobby = p;
  if (!app.me) return;
  app.me.owner = p.owner;
  const mine = p.members.find((m) => m.name === app.me.name);
  if (mine) app.me.role = mine.role;
  if (p.state === "LOBBY") {
    $("talk-input").disabled = false;
    $("overlay").classList.add("hidden");
    app.bomb = null;
    app.state = null;
    renderLobby();
    show("lobby");
    // the room code sits at the top, keep it in view when entering from a scrolled page
    if (previous !== "LOBBY") window.scrollTo(0, 0);
  } else if (p.state === "ARMED") {
    if (previous !== "ARMED") newGame();
    setupGame();
    show("game");
  } else if (p.state === "OVER") {
    if (!previous) {
      setupGame();
      show("game");
    }
    // the owner can change after GAME_OVER, e.g. when the owner was the one who left
    renderResetControl();
  }
}

function renderLobby() {
  const p = app.lobby;
  $("lobby-code").textContent = p.code;
  // a phone cannot open "localhost", so share the LAN address instead
  const base = (app.lanUrl || location.origin).replace(/\/$/, "") + location.pathname;
  const url = base + "?code=" + p.code;
  $("join-url").textContent = url;
  const qrSrc = "/api/qr?text=" + encodeURIComponent(url);
  if ($("qr").getAttribute("src") !== qrSrc) $("qr").src = qrSrc;
  renderMembers(p);
  for (const card of document.querySelectorAll("#role-switch .role-card")) {
    card.classList.toggle("active", card.dataset.role === app.me.role);
  }
  const owner = p.owner === app.me.name;
  $("set-modules").value = String(p.settings.modules);
  $("set-time").value = String(p.settings.time);
  $("set-difficulty").value = p.settings.difficulty;
  $("set-difficulty").disabled = !owner;
  const preset = DIFFICULTIES[p.settings.difficulty];
  const tuned = preset.modules !== p.settings.modules || preset.time !== p.settings.time;
  $("difficulty-hint").textContent = tuned ? "已手動微調模組數或時間。" : "";
  $("set-difficulty").disabled = !owner;
  syncSegments();
  $("set-modules").disabled = !owner;
  $("set-time").disabled = !owner;
  const hasDefuser = p.members.some((m) => m.role === "defuser");
  const hasExpert = p.members.some((m) => m.role === "expert");
  $("btn-start").disabled = !owner || !hasDefuser || !hasExpert;
  $("btn-start").classList.toggle("hidden", !owner);
  let hint = owner ? "你是房主，人到齊就能開始。" : "等房主 " + p.owner + " 開始遊戲。";
  if (owner && !hasDefuser) hint = "還需要 1 位拆彈手。";
  else if (owner && !hasExpert) hint = "還需要至少 1 位專家。";
  $("owner-hint").textContent = hint;
  const [kind, title, detail] = lobbyStatus(p);
  $("lobby-status").className = "status " + kind;
  $("status-title").textContent = title;
  $("status-detail").textContent = detail;
}

function countsText(counts, limits) {
  return Object.keys(ROLE_NAMES).map((role) => ROLE_NAMES[role] + " " + counts[role] + "/" + limits[role]).join("・");
}

function renderMembers(p) {
  const counts = {};
  for (const role of Object.keys(ROLE_NAMES)) counts[role] = p.members.filter((m) => m.role === role).length;
  $("lobby-counts").textContent = "目前人數：" + countsText(counts, p.limits);
  const owner = p.owner === app.me.name;
  const order = Object.keys(ROLE_NAMES);
  const rank = (m) => (m.name === p.owner ? -1 : order.indexOf(m.role));
  const box = $("members");
  box.innerHTML = "";
  for (const m of [...p.members].sort((a, b) => rank(a) - rank(b))) {
    const row = el("div", "member-row role-" + m.role + (m.name === app.me.name ? " me" : ""));
    row.appendChild(el("span", "member-name", m.name));
    row.appendChild(el("span", "tag", ROLE_NAMES[m.role]));
    if (m.name === p.owner) row.appendChild(el("span", "crown", "房主"));
    if (owner && m.name !== app.me.name) {
      const kick = el("button", "btn small kick", "移除");
      kick.type = "button";
      kick.addEventListener("click", () => send("KICK", { name: m.name }));
      row.appendChild(kick);
    }
    box.appendChild(row);
  }
}

const talkIsDrawer = () => window.matchMedia("(max-width: 1099px)").matches;

function clearTalk() {
  $("talk-log").innerHTML = "";
  $("talk-input").value = "";
  $("talk-preview").textContent = "點這裡和隊友對話";
  app.unread = 0;
  app.lastTalk = "";
  openTalk(false);
}

function renderUnread() {
  $("talk-badge").textContent = app.unread > 99 ? "99+" : String(app.unread);
  $("talk-badge").classList.toggle("hidden", !app.unread);
}

function openTalk(open) {
  $("talk").classList.toggle("open", open);
  $("talk-toggle").setAttribute("aria-expanded", String(open));
  if (open) {
    app.unread = 0;
    $("talk-log").scrollTop = $("talk-log").scrollHeight;
  }
  renderUnread();
}

function onChat(p) {
  if (!app.me) return;
  const mine = p.name === app.me.name;
  const log = $("talk-log");
  const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
  const item = el("div", "talk-msg role-" + p.role + (mine ? " mine" : ""));
  const head = el("div", "talk-head");
  head.appendChild(el("b", "", mine ? "你" : p.name));
  head.appendChild(el("span", "talk-role", ROLE_NAMES[p.role]));
  head.appendChild(el("time", "", "#" + p.seq + " " + new Date(p.ts).toLocaleTimeString("zh-TW", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false })));
  item.appendChild(head);
  item.appendChild(el("div", "talk-text", p.text));
  log.appendChild(item);
  if (mine || atEnd) log.scrollTop = log.scrollHeight;
  $("talk-preview").textContent = (mine ? "你" : p.name) + "：" + p.text;
  if (!mine && talkIsDrawer() && !$("talk").classList.contains("open")) {
    app.unread++;
    renderUnread();
  }
}

function initTalk() {
  $("talk-toggle").addEventListener("click", () => openTalk(!$("talk").classList.contains("open")));
  $("talk-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const text = $("talk-input").value.trim();
    if (!text || !app.me) return;
    app.lastTalk = text;
    send("CHAT", { text });
    $("talk-input").value = "";
  });
}

function lobbyStatus(p) {
  const count = (role) => p.members.filter((m) => m.role === role).length;
  const owner = p.owner === app.me.name;
  const mine = "你是" + ROLE_NAMES[app.me.role] + "。";
  if (!count("defuser")) {
    return ["wait", "⏳ 還缺 1 位拆彈手", mine + (p.members.length < 2 ? "等朋友加入後選「拆彈手」，或你自己改選拆彈手。" : "請一位玩家在「我的角色」選拆彈手。")];
  }
  if (!count("expert")) {
    const who = p.members.length < 2 ? "⏳ 等第二位玩家加入（還缺 1 位專家）" : "⏳ 還缺 1 位專家：請一位玩家改選專家";
    return ["wait", who, mine + (owner ? "把房間代碼傳給朋友，或讓朋友掃 QR Code。" : "等人改選專家。")];
  }
  return ["ready", owner ? "✅ 可以開始了！按「開始拆彈」" : "✅ 人到齊了，等房主 " + p.owner + " 按開始", mine];
}

function renderGuide() {
  const s = app.state;
  if (!s || !app.me) return;
  const total = s.solved.length;
  const done = s.solved.filter(Boolean).length;
  const left = Math.max(0, s.strike_limit - s.strikes);
  const guides = {
    defuser: ["你是拆彈手：把看到的東西打在聊天，照指示動手。", "專家可能會問上方的序號、電池數、哪些燈亮著。"],
    expert: ["你是專家：聽拆彈手描述，查手冊，在聊天給明確的下一步。", "序號、電池、燈號要問拆彈手。"],
    spectator: ["你是觀眾：看他們怎麼拆。", "遊戲中不能發言。"],
  };
  $("guide-title").textContent = guides[app.me.role][0];
  $("guide-text").textContent = "已解除 " + done + "/" + total + " 個模組，再錯 " + left + " 次就爆炸。" + guides[app.me.role][1];
}

function addressUrl(text) {
  text = text.trim();
  if (!text) return null;
  try {
    const url = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(text) ? text : "http://" + text);
    return url.protocol === "http:" || url.protocol === "https:" ? url : null;
  } catch (e) {
    return null;
  }
}

function onAddress(value) {
  const url = addressUrl(value);
  for (const input of document.querySelectorAll(".addr-input")) if (input.value !== value) input.value = value;
  for (const hint of document.querySelectorAll(".addr-hint")) {
    hint.innerHTML = "";
    if (url && url.host !== location.host) {
      const link = el("a", "", url.origin + "/");
      link.href = url.origin + "/";
      hint.append("要改連這個伺服器，請開啟 ", link);
    } else if (!url && value.trim()) {
      hint.textContent = "位址格式不正確";
    } else {
      hint.textContent = app.lanHint || "";
    }
  }
}

function initAddress() {
  for (const node of document.querySelectorAll(".server-host")) node.textContent = location.host;
  for (const input of document.querySelectorAll(".addr-input")) input.addEventListener("input", () => onAddress(input.value));
  for (const button of document.querySelectorAll(".addr-copy")) {
    button.addEventListener("click", () => {
      const input = button.parentElement.querySelector("input");
      const fallback = () => { input.select(); toast("請按 Ctrl+C 複製", true); };
      if (!navigator.clipboard) return fallback();
      navigator.clipboard.writeText(input.value).then(() => toast("已複製位址", true), fallback);
    });
  }
  onAddress(location.origin);
  if (["localhost", "127.0.0.1", "[::1]"].includes(location.hostname)) {
    fetch("/api/info").then((r) => r.json()).then((info) => {
      app.lanHint = "本機執行中；同一網路的其他裝置請用 " + info.lan_url;
      app.lanUrl = info.lan_url;
      if (app.me && app.lobby && app.lobby.state === "LOBBY") renderLobby();
      onAddress(document.querySelector(".addr-input").value);
    }).catch(() => {});
  }
}

const DIFFICULTY_LABELS = { low: ["低", "1 模組・5 分"], medium: ["中", "2 模組・3 分"], high: ["高", "3 模組・2 分"] };

function initSegments() {
  for (const id of ["create-difficulty", "set-difficulty"]) {
    const select = $(id);
    const bar = el("div", "segments");
    bar.id = id + "-segments";
    for (const [value, [title, detail]] of Object.entries(DIFFICULTY_LABELS)) {
      const btn = el("button", "segment level-" + value);
      btn.type = "button";
      btn.dataset.value = value;
      btn.append(el("b", "", title), el("span", "", detail));
      btn.addEventListener("click", (event) => {
        event.preventDefault();
        select.value = value;
        select.dispatchEvent(new Event("change"));
        syncSegments();
      });
      bar.appendChild(btn);
    }
    select.classList.add("sr-only");
    select.tabIndex = -1;
    select.after(bar);
    select.addEventListener("change", syncSegments);
  }
  syncSegments();
}

function syncSegments() {
  for (const id of ["create-difficulty", "set-difficulty"]) {
    const select = $(id);
    for (const btn of $(id + "-segments").children) {
      const on = btn.dataset.value === select.value;
      btn.classList.toggle("active", on);
      btn.setAttribute("aria-pressed", String(on));
      btn.disabled = select.disabled;
    }
  }
}

function setupGame() {
  const role = app.me.role;
  $("bomb").classList.toggle("hidden", role === "expert");
  $("manual").classList.toggle("hidden", role !== "expert");
  $("feed-box").classList.toggle("hidden", role === "defuser");
  $("talk-input").disabled = role === "spectator" && !!app.state && app.state.state === "ARMED";
  if (role === "expert" && !$("chat").dataset.ready) {
    $("chat").dataset.ready = "1";
    renderShortcuts();
  }
}

function onState(p) {
  app.state = p;
  app.stateAt = performance.now();
  app.cut = p.cut || [];
  app.solved = p.solved || [];
  if (p.state === "ARMED" && app.me) {
    setupGame();
    show("game");
  }
  renderHud();
  renderGuide();
  renderBomb();
}

function remainingMs() {
  const s = app.state;
  if (!s) return 0;
  if (s.state !== "ARMED") return s.remaining_ms;
  return Math.max(0, s.remaining_ms - (performance.now() - app.stateAt) * s.rate);
}

function formatTime(ms) {
  const whole = Math.max(0, Math.floor(ms / 1000));
  return Math.floor(whole / 60) + ":" + String(whole % 60).padStart(2, "0");
}

function tick() {
  if (app.state) {
    const ms = remainingMs();
    $("timer").textContent = formatTime(ms);
    const armed = app.state.state === "ARMED";
    $("timer").classList.toggle("urgent", armed && ms < 30000);
    $("view-game").classList.toggle("danger", armed && (ms < 30000 || app.state.strikes >= app.state.strike_limit - 1));
  }
  requestAnimationFrame(tick);
}

function renderHud() {
  const s = app.state;
  if (!s) return;
  $("rate").textContent = s.rate > 1.001 ? "倒數加速 ×" + s.rate.toFixed(2) : "剩餘時間";
  const strikes = $("strikes");
  strikes.innerHTML = "";
  strikes.appendChild(el("span", "strike-label", "失誤 " + s.strikes + "/" + s.strike_limit));
  for (let i = 0; i < s.strike_limit; i++) strikes.appendChild(el("div", "strike" + (i < s.strikes ? " on" : ""), "✕"));
  const info = $("hud-info");
  info.innerHTML = "";
  info.appendChild(el("span", "tag", "房間 " + app.me.code));
  info.appendChild(el("span", "tag", ROLE_NAMES[app.me.role] + " " + app.me.name));
  const b = app.bomb;
  if (b) {
    info.appendChild(el("span", "tag", "序號 " + b.serial));
    info.appendChild(el("span", "tag", "電池 " + b.batteries));
    for (const ind of b.indicators) info.appendChild(el("span", "tag " + (ind.lit ? "lit" : "unlit"), (ind.lit ? "● " : "○ ") + ind.label + (ind.lit ? " 燈亮" : " 燈暗")));
  }
}

function renderBomb() {
  const box = $("bomb");
  const b = app.bomb;
  if (!b || !app.me || app.me.role === "expert") return;
  // replacing a button under a finger loses its click, so wait until the finger is lifted
  app.redraw = app.touching;
  if (app.touching) return;
  renderHud();
  const active = app.me.role === "defuser" && app.state && app.state.state === "ARMED";
  box.innerHTML = "";
  b.modules.forEach((mod, i) => {
    const card = el("div", "module mod-" + mod.type + (app.solved[i] ? " solved" : ""));
    if (app.solved[i] && !app.celebrated[i]) {
      app.celebrated[i] = true;
      card.classList.add("just-solved");
    }
    const head = el("div", "module-head");
    head.appendChild(el("span", "", "模組 " + (i + 1) + "・" + MODULE_NAMES[mod.type]));
    head.appendChild(el("span", "module-led"));
    card.appendChild(head);
    card.appendChild(el("p", "module-hint", MODULE_HINTS[mod.type]));
    const live = active && !app.solved[i];
    if (mod.type === "wires") card.appendChild(renderWires(mod, i, live));
    if (mod.type === "button") card.appendChild(renderButton(mod, i, live));
    if (mod.type === "portlock") card.appendChild(renderPortlock(mod, i, live));
    box.appendChild(card);
  });
}

function startTouch() {
  clearTimeout(app.touchTimer);
  app.touching = true;
}

// the click comes after pointerup, on touch screens a moment later
function endTouch(delay) {
  if (!app.touching) return;
  clearTimeout(app.touchTimer);
  app.touchTimer = setTimeout(() => {
    app.touching = false;
    if (app.redraw) renderBomb();
  }, delay);
}

function renderWires(mod, index, live) {
  const wrap = el("div", "wires");
  const cut = app.cut[index] || [];
  mod.colors.forEach((color, k) => {
    const number = k + 1;
    const wire = el("button", "wire" + (cut.includes(number) ? " cut" : ""));
    wire.type = "button";
    wire.appendChild(el("span", "term", String(number)));
    wire.appendChild(el("span", "cable c-" + color));
    wire.appendChild(el("span", "name", color));
    wire.disabled = !live || cut.includes(number);
    wire.addEventListener("click", () => send("ACTION", { module: index, op: "cut", wire: number }));
    wrap.appendChild(wire);
  });
  return wrap;
}

function renderButton(mod, index, live) {
  const wrap = el("div", "button-wrap");
  const button = el("button", "big-button c-" + mod.color, mod.label);
  button.type = "button";
  const strip = el("div", "strip " + (app.held[index] ? "c-" + app.held[index] : "off"));
  if (app.held[index]) button.classList.add("down");
  if (live) {
    button.addEventListener("pointerdown", (event) => {
      event.preventDefault();
      if (app.locked && app.pressing === index) return releaseButton(true);
      pressButton(index, button, false);
    });
    button.addEventListener("contextmenu", (event) => event.preventDefault());
  } else {
    button.disabled = true;
  }
  wrap.appendChild(button);
  wrap.appendChild(strip);
  if (live) {
    // holds without a finger on the button, so one person can still type in the chat;
    // kept apart from the big button so a quick tap there is always a tap
    const latch = el("button", "btn small hold-latch", app.locked && app.pressing === index ? LATCH_ON : LATCH_OFF);
    latch.type = "button";
    latch.addEventListener("click", () => {
      if (app.locked && app.pressing === index) return releaseButton(true);
      if (pressButton(index, button, true)) latch.textContent = LATCH_ON;
    });
    wrap.appendChild(latch);
  }
  return wrap;
}

function renderPortlock(mod, index, live) {
  const wrap = el("div", "portlock");
  wrap.appendChild(el("div", "lcd", mod.protocol));
  const input = el("input", "code-input");
  input.maxLength = 4;
  input.inputMode = "numeric";
  input.placeholder = "____";
  input.disabled = !live;
  input.value = (app.codes && app.codes[index]) || "";
  const update = (value) => {
    app.codes = app.codes || {};
    app.codes[index] = value.replace(/\D/g, "").slice(0, 4);
    input.value = app.codes[index];
  };
  input.addEventListener("input", () => update(input.value));
  const submit = () => {
    if (input.value.length !== 4) return toast("密碼要 4 位數字");
    send("ACTION", { module: index, op: "submit", code: input.value });
    update("");
  };
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") submit(); });
  wrap.appendChild(input);
  const pad = el("div", "keypad");
  for (const key of ["1", "2", "3", "4", "5", "6", "7", "8", "9", "清除", "0", "送出"]) {
    const btn = el("button", "btn" + (key === "送出" ? " primary" : ""), key);
    btn.type = "button";
    btn.disabled = !live;
    btn.addEventListener("click", () => {
      if (key === "清除") update("");
      else if (key === "送出") submit();
      else update(input.value + key);
    });
    pad.appendChild(btn);
  }
  wrap.appendChild(pad);
  return wrap;
}

function pressButton(index, button, locked) {
  if (app.pressing !== null) return false;
  app.pressing = index;
  app.locked = locked;
  button.classList.add("down");
  send("ACTION", { module: index, op: "press" });
  return true;
}

function showStrip(color) {
  const strip = document.querySelector("#bomb .strip");
  if (strip) strip.className = "strip c-" + color;
}

function releaseButton(force) {
  if (app.pressing === null || (app.locked && force !== true)) return;
  app.locked = false;
  const index = app.pressing;
  app.pressing = null;
  send("ACTION", { module: index, op: "release" });
}

function renderShortcuts() {
  const box = $("shortcuts");
  box.innerHTML = "";
  for (const [label, query] of SHORTCUTS) {
    const btn = el("button", "btn", label);
    btn.type = "button";
    btn.addEventListener("click", () => ask(query));
    box.appendChild(btn);
  }
}

function ask(text, context) {
  text = text.trim();
  if (!text) return;
  const bubble = el("div", "bubble me", text);
  $("chat").appendChild(bubble);
  scrollChat();
  send("QUERY", { text, context: context || app.context });
}

function scrollChat() {
  const chat = $("chat");
  chat.scrollTop = chat.scrollHeight;
}

function onManual(p) {
  const chat = $("chat");
  const bubble = el("div", "bubble " + (p.kind === "page" || p.kind === "index" ? "page" : "sys"));
  app.context = p.kind === "clarify" ? p.context : null;
  if (p.kind === "page" || p.kind === "index") {
    bubble.appendChild(el("h4", "", p.title));
    if (p.intro) bubble.appendChild(el("div", "", p.intro));
    const list = el("ul");
    for (const line of p.lines || []) list.appendChild(el("li", "", line));
    bubble.appendChild(list);
    if (p.table) {
      const table = el("table");
      for (const row of p.table) {
        const tr = el("tr", row.protocol === p.highlight ? "hl" : "");
        tr.appendChild(el("td", "", row.protocol));
        tr.appendChild(el("td", "", String(row.port)));
        table.appendChild(tr);
      }
      bubble.appendChild(table);
    }
    if (p.entries) bubble.appendChild(choiceButtons(p.entries.map((e) => [e.label, e.query])));
  } else if (p.kind === "clarify") {
    bubble.appendChild(el("div", "", p.question));
    bubble.appendChild(choiceButtons(p.choices.map((c) => [c + " 條", c]), p.context));
  } else {
    bubble.appendChild(el("div", "", p.message));
    if (p.suggestions) bubble.appendChild(choiceButtons(p.suggestions.map((s) => [s.label, s.query])));
  }
  bubble.appendChild(el("span", "meta", "伺服器查詢 " + p.elapsed_ms + " ms"));
  chat.appendChild(bubble);
  // keep the title of a long page in view instead of jumping to its end
  chat.scrollTop += bubble.getBoundingClientRect().top - chat.getBoundingClientRect().top - 12;
}

function choiceButtons(items, context) {
  const box = el("div", "choices");
  for (const [label, query] of items) {
    const btn = el("button", "btn", label);
    btn.type = "button";
    btn.addEventListener("click", () => ask(query, context));
    box.appendChild(btn);
  }
  return box;
}

function feed(html, cls) {
  const box = $("feed");
  const item = el("div", "feed-item" + (cls ? " " + cls : ""));
  item.innerHTML = html;
  box.prepend(item);
}

function shake() {
  const body = $("game-body");
  body.classList.remove("shake");
  void body.offsetWidth;
  body.classList.add("shake");
  const flash = $("view-game");
  flash.classList.remove("hit");
  void flash.offsetWidth;
  flash.classList.add("hit");
}

function renderResetControl() {
  const owner = app.me && app.lobby && app.lobby.owner === app.me.name;
  $("btn-reset").classList.toggle("hidden", !owner);
  $("reset-hint").textContent = owner ? "" : "等房主開下一局";
}

function onGameOver(p) {
  const win = p.result === "defused";
  const title = $("result-title");
  title.textContent = win ? "炸彈解除" : p.result === "aborted" ? "遊戲中止" : "轟！爆炸了";
  title.className = "result-title " + (win ? "win" : "lose");
  $("result-reason").textContent = p.reason;
  const stats = $("result-stats");
  stats.innerHTML = "";
  const items = [
    [formatTime(p.remaining_ms), "剩餘時間"],
    [p.strikes, "失誤次數"],
    [p.queries, "查詢次數"],
    [p.clarify, "反問次數"],
    [p.avg_query_ms + " ms", "平均查詢"],
    [p.max_query_ms + " ms", "最慢查詢"],
  ];
  for (const [value, label] of items) {
    const stat = el("div", "stat");
    stat.appendChild(el("b", "", String(value)));
    stat.appendChild(el("span", "", label));
    stats.appendChild(stat);
  }
  const list = $("result-answers");
  list.innerHTML = "";
  for (const answer of p.answers) list.appendChild(el("li", "", answer));
  renderResetControl();
  $("overlay").classList.remove("hidden");
  $("talk-input").disabled = false;
  app.pressing = null;
}

function pickRole(role) {
  app.role = role;
  for (const card of document.querySelectorAll("#role-picker .role-card")) card.classList.toggle("active", card.dataset.role === role);
}

function readName() {
  const name = $("name").value.trim();
  if (!name) {
    toast("先輸入暱稱");
    $("name").focus();
    return null;
  }
  return name;
}

function init() {
  const params = new URLSearchParams(location.search);
  const code = params.get("code");
  if (code && /^\d{4}$/.test(code)) {
    $("join-code").value = code;
    pickRole("expert");
  } else {
    pickRole("defuser");
  }
  $("name").value = localStorage.getItem("defuse-name") || "";
  for (const card of document.querySelectorAll("#role-picker .role-card")) card.addEventListener("click", () => pickRole(card.dataset.role));
  for (const card of document.querySelectorAll("#role-switch .role-card")) card.addEventListener("click", () => send("SET_ROLE", { role: card.dataset.role }));
  $("btn-create").addEventListener("click", () => {
    const name = readName();
    if (name) send("CREATE_ROOM", { name, role: app.role, difficulty: $("create-difficulty").value, modules: Number($("create-modules").value), time: Number($("create-time").value) }, null);
  });
  $("btn-join").addEventListener("click", () => {
    const name = readName();
    const room = $("join-code").value.trim();
    if (!name) return;
    if (!/^\d{4}$/.test(room)) return toast("房間代碼是 4 位數字");
    send("JOIN", { name, role: app.role }, room);
  });
  $("join-code").addEventListener("keydown", (event) => { if (event.key === "Enter") $("btn-join").click(); });
  const settings = () => send("SETTINGS", { modules: Number($("set-modules").value), time: Number($("set-time").value) });
  $("set-modules").addEventListener("change", settings);
  $("set-time").addEventListener("change", settings);
  $("set-difficulty").addEventListener("change", () => send("SETTINGS", { difficulty: $("set-difficulty").value }));
  $("create-difficulty").addEventListener("change", () => {
    const preset = DIFFICULTIES[$("create-difficulty").value];
    $("create-modules").value = String(preset.modules);
    $("create-time").value = String(preset.time);
  });
  $("btn-rules").addEventListener("click", () => $("rules-modal").classList.remove("hidden"));
  $("btn-rules-close").addEventListener("click", () => $("rules-modal").classList.add("hidden"));
  $("rules-modal").addEventListener("click", (event) => { if (event.target === $("rules-modal")) $("rules-modal").classList.add("hidden"); });
  window.addEventListener("keydown", (event) => { if (event.key === "Escape") $("rules-modal").classList.add("hidden"); });
  $("join-code").addEventListener("input", () => {
    const code = $("join-code").value.trim();
    if (/^\d{4}$/.test(code)) send("ROOM_INFO", {}, code);
  });
  initSegments();
  initAddress();
  initTalk();
  if (code && /^\d{4}$/.test(code)) {
    $("invite").textContent = "朋友邀請你加入房間 " + code + "：輸入暱稱、選角色，再按「加入朋友的房間」。";
    $("invite").classList.remove("hidden");
    $("home-split").classList.add("invited");
  }
  if (/^\d{4}$/.test($("join-code").value)) send("ROOM_INFO", {}, $("join-code").value);
  $("btn-start").addEventListener("click", () => send("START"));
  $("btn-reset").addEventListener("click", () => send("RESET"));
  $("btn-leave").addEventListener("click", () => {
    send("LEAVE");
    app.me = null;
    reconnect();
    history.replaceState(null, "", location.pathname);
    show("home");
  });
  $("ask-form").addEventListener("submit", (event) => {
    event.preventDefault();
    ask($("ask").value);
    $("ask").value = "";
  });
  window.addEventListener("pointerup", releaseButton);
  window.addEventListener("pointercancel", releaseButton);
  window.addEventListener("blur", releaseButton);
  $("bomb").addEventListener("pointerdown", startTouch, true);
  $("bomb").addEventListener("click", () => endTouch(0));
  for (const type of ["pointerup", "pointercancel", "blur"]) window.addEventListener(type, () => endTouch(300));
  // 頁面關閉時通知伺服器離開
  window.addEventListener("pagehide", () => { if (app.me && app.ready) send("LEAVE"); });
  connect();
  requestAnimationFrame(tick);
}

init();
