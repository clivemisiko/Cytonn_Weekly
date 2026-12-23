"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const S = { all: false, tool: null, convo: 0, week: "", plan: null, hello: null, section: null, asks: [], optional: [], skipped: new Set(), active: null,
            queue: [], extras: false, chip: null, poll: null };
const ICONS = {
  trend: '<path d="M3 17l6-6 4 4 8-8M15 7h6v6"/>',
  bars: '<path d="M4 20V10M10 20V4M16 20v-8M22 20H2"/>',
  card: '<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M2 10h20"/>',
  home: '<path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
  all: '<path d="M4 6h16M4 12h16M4 18h10"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
  rank: '<path d="M8 4h8v5a4 4 0 0 1-8 0zM8 6H4a4 4 0 0 0 4 4M16 6h4a4 4 0 0 1-4 4M12 13v4M8 21h8M9 21l1-4h4l1 4"/>',
  bill: '<path d="M6 3h12v18l-3-2-3 2-3-2-3 2zM9 8h6M9 12h6"/>',
  bank: '<path d="M3 10l9-6 9 6zM5 10v8M10 10v8M14 10v8M19 10v8M3 21h18"/>',
  download: '<path d="M12 3v12M7 10l5 5 5-5M4 21h16"/>',
};
const STEPS = ["Fetch", "Your inputs", "Draft", "Check", "Word file"];

// ---------- small helpers ----------------------------------------------------------------------------------------------

function el(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") n.className = v;
    else if (k === "html") n.innerHTML = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) n.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) n.append(k.nodeType ? k : document.createTextNode(k));
  return n;
}
const icon = (name) => el("span", { html: `<svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ICONS.all}</svg>` });
// The side list's icon; its colour says where the page stands, and the words beside it say the same.
function railIcon(name, state) { const n = icon(name); n.className = `ri ${state}`; return n; }
// Each new conversation gets a number; an answer that arrives after the analyst moved on is dropped, not posted into the new chat.
const current = () => { const n = S.convo; return () => n === S.convo; };
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const title = (slug) => S.plan?.sections.find((s) => s.slug === slug)?.title || TOOLS.find((t) => t.slug === slug)?.title || slug;

function drawMarks() {
  const svg = `<svg viewBox="0 0 96 96" style="width:100%;height:100%;stroke:none" aria-hidden="true">
    <path d="M12 44a36 36 0 0 0 70 18" fill="none" stroke="#e8432b" stroke-width="7" stroke-linecap="round"/>
    <path d="M30 84a36 36 0 0 0 46-10" fill="none" stroke="#8e44ad" stroke-width="7" stroke-linecap="round"/>
    <path d="M54 86a36 36 0 0 0 30-26" fill="none" stroke="#29a8e0" stroke-width="7" stroke-linecap="round"/>
    <path d="M22 22a36 36 0 0 0-10 22" fill="none" stroke="#49b315" stroke-width="7" stroke-linecap="round"/>
    <circle cx="52" cy="40" r="30" fill="#006b5b"/>
    <path d="M52 24c1.6 9 5 12.4 14 14-9 1.6-12.4 5-14 14-1.6-9-5-12.4-14-14 9-1.6 12.4-5 14-14z" fill="#fff"/></svg>`;
  document.querySelectorAll("[data-mark]").forEach((n) => { n.innerHTML = svg; });
}

// Every call goes through here, so every failure is a card: the server's own, or one for a server that is not there.
// Someone else's section may be looked at and downloaded freely; the first change to it asks, once per week and section.
const CHANGES = /^\/api\/(prepare|focus|sources|upload|form|snip|draft|review|charts|final)\//;
const agreed = new Set();
function theirs(slug) {
  const s = S.plan?.sections.find((x) => x.slug === slug);
  return s && s.who && !s.mine && !agreed.has(`${S.week}:${slug}`) ? s.who : "";
}

// Only someone running the assistant on their own computer can restart it, so only they are told how.  Analysts on the live
// site get a plain message instead.
const ON_PC = ["localhost", "127.0.0.1", "[::1]", ""].includes(location.hostname);
function unreachable() {
  const reload = [{ label: "Reload", do: "reload" }];
  if (ON_PC) return { title: "I can't reach my server", tone: "error",
    why: "The page is open but the assistant's server isn't answering, so nothing you do here can be saved.",
    fix: ["Check the terminal where you started the assistant is still running.", "Start it again with the command below, then reload this page."],
    command: "python -m uvicorn server:app --port 8010", actions: reload, label: "What to do", fine: false };
  if (navigator.onLine === false) return { title: "You're offline", tone: "warn",
    why: "This device has lost its internet connection, so I can't load or save anything right now.",
    fix: ["Check your Wi-Fi or mobile data.", "Reload this page once you're back online."], actions: reload, label: "What to do", fine: false };
  return { title: "The assistant is unavailable right now", tone: "error",
    why: "I can't reach the assistant at the moment. It may be restarting, or your connection may have dropped. Nothing you do here can be saved until it's back.",
    fix: ["Check your internet connection.", "Wait a minute, then reload this page.", "If it still doesn't load, let Clive know."], actions: reload, label: "What to do", fine: false };
}

// ---------- showing that something is happening ---------------------------------------------------------------------------

// A turning circle and what is going on, so a wait never looks like nothing.  Only a job that takes a minute or more
// (timer) counts the time.  It ends when it is stopped (stop(true) fades it out first), or by itself once the analyst has moved on.
function working(text, { timer = false, alive = current() } = {}) {
  const t0 = Date.now(), clock = timer ? el("span", { "aria-hidden": "true" }) : null;   // a screen reader hears the words, not every second
  const line = el("p", { class: "pulse" }, el("span", { class: "spin", "aria-hidden": "true" }), el("span", {}, `${text}…`), clock);
  const stop = (fade = false) => {
    clearInterval(beat);
    if (!fade || reducedMotion()) return line.remove();
    line.classList.add("leaving");
    setTimeout(() => line.remove(), 350);
  };
  const tick = () => { if (!alive()) return stop(); if (clock) clock.textContent = mmss(Date.now() - t0); };
  const beat = setInterval(tick, 1000);
  tick();
  return { line, stop };
}

// What a call is doing, in the analyst's words; the first that matches.  A call nobody named still says "Working".
const WAITS = [
  [/^GET \/api\/(hello|session|active)\b/, "Getting things ready"],
  [/^GET \/api\/plan\//, "Looking at what each section needs"],
  [/^GET \/api\/history\//, "Opening earlier messages"],
  [/^GET \/api\/last\//, "Checking where this was left"],
  [/^GET \/api\/asks\//, "Checking what is still needed"],
  [/^GET \/api\/charts\//, "Checking which charts are missing"],
  [/^PUT \/api\/charts\//, "Saving the chart"],
  [/^GET \/api\/sources\//, "Checking where a link can go"],
  [/^POST \/api\/sources\//, "Saving that link"],
  [/^POST \/api\/draft\//, "Starting the draft"],
  [/^GET \/api\/review\//, "Opening the review"],
  [/^POST \/api\/final\//, "Reading your edited file"],
  [/^GET \/api\/(download\/|mmf\/.*\/pdf|notice\/.*\.docx)/, "Getting the file ready"],
  [/^PUT \/api\/mmf\/.*\/snip/, "Saving the snip"],
  [/^POST \/api\/mmf\/.*\/generate/, "Making the ranking"],
  [/^GET \/api\/mmf\//, "Opening that day"],
  [/^GET \/api\/notice\//, "Opening the history"],
  [/^GET \/api\/(downloads|assignments|activity|auth\/users)\b/, "Opening the page"],
  [/^POST \/api\/auth\/login/, "Signing in"],
  [/^POST \/api\/(form|focus|review|snip|mmf)\/|^PUT \/api\/assignments/, "Saving"],
];
const waitText = (path, method = "GET") => WAITS.find(([re]) => re.test(`${method} ${path}`))?.[1] || "Working";

// Every call that takes more than a moment says so in a banner at the top of the screen, which fades away when it is done.
function announce(path, method) {
  const alive = current();
  let shown;
  const timer = setTimeout(() => {
    if (!alive()) return;
    shown = working(waitText(path, method), { alive });
    $("#working").append(shown.line);
  }, 400);
  return () => { clearTimeout(timer); shown?.stop(true); };
}

// quiet: the caller shows its own line for this call, or it is one of many small looks at something already on show.
async function api(path, opts = {}) {
  const who = (opts.method || "GET") !== "GET" && CHANGES.test(path) && theirs(S.section);
  if (who) {
    if (!window.confirm(`This is ${who}'s section. Carry on anyway?`)) throw { card: { title: `${title(S.section)} is left as ${who} has it`, tone: "info",
      why: "Nothing was changed. You can still read the draft and download it.", fix: [] } };
    agreed.add(`${S.week}:${S.section}`);
  }
  let res;
  const done = opts.quiet ? null : announce(path, opts.method);
  try {
    res = await fetch(path, opts);
  } catch {
    throw { card: unreachable() };
  } finally { done?.(); }
  if (res.status === 401 && ME) { sessionStorage.setItem("cwa-toast", "Your sign-in ended. Please sign in again"); location.reload(); }   // the sign-in ran out
  if (res.ok) return res.headers.get("content-type")?.includes("json") ? res.json() : res;
  // on the live site a server that is down or restarting shows as the proxy's 502, 503 or 504, not as a network error
  if (!ON_PC && [502, 503, 504].includes(res.status)) throw { card: unreachable() };
  let body = null;
  try { body = await res.json(); } catch { /* not JSON */ }
  // a bare "Not Found" is a route the running server doesn't have: it was started before this page's code
  const stale = ON_PC && res.status === 404 && body?.detail === "Not Found" && { title: "Restart the assistant's server", tone: "info",
    why: "This page is newer than the server that is running, so the server can't do this yet.",
    fix: ["Stop the server in its terminal with Ctrl+C.", "Start it again with the command below, then reload this page."],
    command: "python -m uvicorn server:app --port 8010", actions: [{ label: "Reload", do: "reload" }] };
  const card = body?.detail?.card || stale || { title: "That didn't work", tone: "error",
    why: typeof body?.detail === "string" ? body.detail : `The server answered ${res.status}.`, fix: ["Try again."] };
  throw { card };
}

// ---------- rendering ----------------------------------------------------------------------------------------------------

const thread = () => $("#thread");
function scrollDown() { const t = thread(); t.scrollTop = t.scrollHeight; }

function say(...content) {
  const avatar = el("span", { class: "avatar mark", "data-mark": "" });
  const li = el("li", { class: "msg" }, avatar, el("div", { class: "bubble" }, ...content));
  thread().append(li);
  drawMarks();
  typeOut(li);
  scrollDown();
  return li.querySelector(".bubble");
}

// A reply thinks for a moment, then appears word by word, one message after another.  The text is all in the page from the
// start (screen readers, the saved history and the code that reads it see it whole); only its appearance is timed.
const THINK = 550;
let typedUntil = 0;
function typeOut(li) {
  if (reducedMotion()) return;
  const bubble = li.querySelector(".bubble"), walker = document.createTreeWalker(bubble, NodeFilter.SHOW_TEXT), texts = [];
  while (walker.nextNode()) if (!walker.currentNode.parentElement.closest("button, select, option, textarea, table, svg, code, .steps, .stats, .pulse, ul.ticks")) texts.push(walker.currentNode);
  const total = texts.reduce((n, t) => n + t.data.split(/\s+/).filter(Boolean).length, 0);
  const step = Math.min(35, 1800 / (total || 1));   // a long reply types faster, so none takes more than about two seconds
  // its turn comes when the reply before it has finished, but never so late that several cards leave a blank gap
  const now = performance.now(), start = Math.min(Math.max(now, typedUntil), now + 1500) - now, from = start + THINK;
  let n = 0;
  texts.forEach((t) => t.replaceWith(...t.data.split(/(\s+)/).filter(Boolean).map((part) =>
    (/^\s+$/.test(part) ? part : el("span", { class: "w", style: `animation-delay:${Math.round(from + step * n++)}ms` }, part)))));
  const end = from + step * n;
  typedUntil = now + end;
  // a box, a card or a button shows with its first word, or after the words if it has none of its own
  bubble.querySelectorAll("*:not(.w, .spin, svg *)").forEach((x) => {
    x.classList.add("after");
    x.style.animationDelay = x.querySelector(".w")?.style.animationDelay || `${Math.round(end)}ms`;
  });
  li.style.setProperty("--start", `${Math.round(start)}ms`);
  li.classList.add("typing");
  li.style.setProperty("--think", `${Math.round(from)}ms`);
  setTimeout(() => li.classList.remove("typing"), end + 400);
}
function me(text) {
  // the analyst has moved on, so nothing said before waits to be typed: left waiting, those replies are blank gaps in the chat
  document.querySelectorAll(".msg.typing").forEach((n) => n.classList.remove("typing"));
  typedUntil = 0;
  thread().append(el("li", { class: "msg me" }, el("div", { class: "bubble" }, text)));
  scrollDown();
}
const p = (text) => el("p", {}, text);

function problem(card) {
  const sym = card.tone === "warn" ? "!" : card.tone === "info" ? "i" : "×";
  const box = el("div", { class: `card problem ${card.tone || "error"}`, role: card.tone === "error" ? "alert" : "status" },
    el("h3", {}, el("span", { class: "sym", "aria-hidden": "true" }, sym), el("span", {}, card.title)),
    el("p", { class: "label" }, "Why"), el("p", { class: "why" }, card.why || ""),
    card.fix?.length ? [el("p", { class: "label" }, "What to do"), el("ol", {}, card.fix.map((f) => el("li", {}, f)))] : null,
    card.command ? el("div", { class: "cmd" }, el("code", {}, card.command),
      el("button", { type: "button", onclick: (e) => copy(card.command, e.target) }, "Copy")) : null,
    card.actions?.length ? el("div", { class: "actions" }, card.actions.map((a, i) =>
      el("button", { type: "button", class: i ? "ghost" : "primary", onclick: () => act(a.do) }, a.label))) : null);
  const b = say(box);
  b.style.padding = "0"; b.style.border = "0"; b.style.background = "none";
  box.style.borderRadius = "4px 18px 18px 18px"; box.style.padding = "14px 16px";
  return box;
}
async function copy(text, btn) {
  try { await navigator.clipboard.writeText(text); btn.textContent = "Copied"; }
  catch { btn.textContent = "Select and copy"; }
}
function fail(err) { problem(err?.card || { title: "That didn't work", why: String(err), fix: ["Try again."] }); }

function tracker(now) {
  return el("ol", { class: "steps", "aria-label": "Progress" }, STEPS.map((s, i) =>
    el("li", { class: i < now ? "done" : i === now ? "now" : "" , "aria-current": i === now ? "step" : false }, s)));
}

// ---------- start and home -----------------------------------------------------------------------------------------------

async function boot() {
  drawMarks();
  applyTheme(localStorage.getItem("cwa-theme") || "light");
  try {
    S.hello = await api("/api/hello");
  } catch (err) { $("#setup").append(homeProblem(err.card)); return; }
  const sel = $("#week");
  sel.replaceChildren(...S.hello.weeks.map((w) => el("option", { value: w.value }, w.label)));
  S.week = S.hello.weeks[0].value;
  showModel();
  await loadPlan();
  const running = await api("/api/active").catch(() => null);
  if (running?.id && !location.search) {   // an address that names a page wins
    S.week = running.week; $("#week").value = running.week; await loadPlan();
    introduce(running.section);
  }
}

function showModel() {
  const h = S.hello;
  $("#model-pill").textContent = h.provider ? `${h.provider === "local" ? "Ollama" : "Bedrock"} · ${h.model}` : "No model switched on";
  $("#dev-pill").hidden = !h.dev;
  $("#setup").replaceChildren(h.problem ? homeProblem(h.problem) : "");
}

function homeProblem(card) {
  const box = el("div", { class: `card problem ${card.tone || "error"}`, role: "alert", style: "text-align:left;margin-top:16px;border-radius:14px;padding:14px 16px" },
    el("h3", {}, el("span", { class: "sym" }, "!"), card.title), el("p", { class: "why" }, card.why),
    el("p", { class: "label" }, card.label || "Before you draft"), el("ol", {}, (card.fix || []).map((f) => el("li", {}, f))),
    card.command ? el("div", { class: "cmd" }, el("code", {}, card.command), el("button", { type: "button", onclick: (e) => copy(card.command, e.target) }, "Copy")) : null,
    card.fine === false ? null : el("p", { class: "fine", style: "text-align:left" }, "You can still look around and give me your inputs; only drafting waits for this."),
    el("div", { class: "actions" }, (card.actions || []).map((a) => el("button", { type: "button", class: "ghost", onclick: () => act(a.do) }, a.label))));
  return box;
}

async function loadPlan() {
  const week = S.week;
  let plan;
  try {
    plan = await api(`/api/plan/${week}`);
  } catch (err) { if (week === S.week) $("#starters").replaceChildren(homeProblem(err.card)); return; }
  if (week !== S.week) return;   // the analyst picked another week while this one loaded
  S.plan = plan;
  $("#week-label").textContent = `· week ending ${S.plan.week_label}`;
  drawMine(); drawStarters(); drawRail(); drawChips(S.chip || S.plan.suggested);
}

// Who has a section this week, in the words the card, the rail and the section's banner all use.
const holder = (s) => (s.mine ? "yours" : s.who ? s.who : "");

function banner(text, mine) { return el("p", { class: mine ? "assigned mine" : "assigned" }, text); }

function drawMine() {
  const mine = S.plan.sections.filter((s) => s.mine).map((s) => s.title);
  $("#mine").replaceChildren(...(mine.length ? [banner(`You're assigned ${mine.join(" and ")} this week.`, true)] : []));
}

function need(s) {
  if (s.drafted) return s.file && s.file !== "drafted" ? cap(s.file).slice(0, -1) : "Drafted this week · download or redraft";
  if (s.hint) return s.hint;
  if (!s.needs.length) return "Ready now: I need nothing from you";
  return `I need ${plural(s.needs.length, "thing")} from you`;
}

function drawStarters() {
  const order = [...S.plan.sections].sort((a, b) => (a.blocked - b.blocked) || (a.drafted - b.drafted) || (a.needs.length - b.needs.length));
  const cards = order.map((s) => el("button", { type: "button", class: "starter", onclick: () => introduce(s.slug) },
    s.slug === S.plan.suggested ? el("span", { class: "badge" }, "Quickest start") : null,
    el("span", { class: "ico" }, icon(s.icon)), el("span", {}, el("b", {}, s.title), el("small", {}, need(s)),
      holder(s) ? el("small", { class: "holder" }, s.mine ? "Assigned to you" : `Assigned to ${s.who}`) : null)));
  const left = order.filter((s) => !s.drafted).length;
  cards.push(el("button", { type: "button", class: "starter all", onclick: () => doAll() },
    el("span", { class: "ico" }, icon("all")),
    el("span", {}, el("b", {}, "Draft them all, quickest first"),
      el("small", {}, left ? `${left} left this week. I'll go section by section and only stop when I need you.` : "Everything is drafted this week. I'll redraft each in turn."))));
  $("#starters").replaceChildren(...cards);
}

function drawRail() {
  drawTools();
  $("#rail-sections").replaceChildren(...S.plan.sections.map((s) => el("li", {},
    el("button", { type: "button", "aria-current": S.section === s.slug ? "true" : false, onclick: () => introduce(s.slug) },
      railIcon(s.icon, s.drafted ? "done" : s.needs.length || s.blocked ? "needs" : "ready"), s.title,
      el("small", {}, [s.drafted ? s.file || "drafted" : s.blocked ? "needs Bedrock" : s.needs.length ? `needs ${s.needs.length}` : "ready", holder(s)].filter(Boolean).join(" · "))))));
}

function drawChips(slug) {
  S.chip = slug;
  $("#chips").replaceChildren(...S.plan.sections.map((s) => el("button", { type: "button", class: "chip", role: "tab",
    "aria-selected": s.slug === slug ? "true" : "false", onclick: () => drawChips(s.slug) }, s.title)));
  const s = S.plan.sections.find((x) => x.slug === slug);
  const row = (text, tag, cls) => el("li", {}, el("button", { type: "button", onclick: () => introduce(s.slug) }, el("span", {}, text), el("span", { class: `tag ${cls}` }, tag)));
  $("#rows").replaceChildren(
    el("li", {}, el("div", {}, el("span", { class: "muted" }, s.blurb))),
    ...s.fetches.map((f) => row(f, "I fetch this", "")),
    ...s.needs.map((n) => row(n, "I'll ask you", "warn")),
    ...s.optional.slice(0, 4).map((n) => row(n, "optional", "")));
}

function goHome() {
  remember("");
  stopPoll();
  flush(); S.cid = null; S.hsec = null;
  S.convo++;
  Object.assign(S, { all: false, tool: null, section: null, active: null, queue: [], skipped: new Set(), extras: false });
  $("#chat").hidden = true; $("#home").hidden = false; thread().replaceChildren();
  $("#ask-home").focus();
  return loadPlan();
}

// ---------- a section: prepare, ask, draft ------------------------------------------------------------------------------

// ---------- memory: every section keeps its conversations ------------------------------------------------------------------
// What is said in a section is saved under that section (a "segment"), and opening the section again shows the earlier
// ones above, read only. A chat started from "New chat" is filed under the section it ends up working on.
const hist = { timer: 0, saving: Promise.resolve() };
const newId = () => Math.random().toString(36).slice(2, 10) + Date.now().toString(36);

function snapshot() {
  if (!S.cid) return "";
  const box = document.createElement("div");
  const mine = [...thread().children].filter((n) => n.dataset.seg === S.cid);
  if (mine.length < 2) return "";   // only the opening message: nothing was done here, so nothing to keep
  mine.filter((n) => !n.contains(S.activeBox)).forEach((n) => {   // the card still waiting is asked again on return, so a copy would show it twice
    const c = n.cloneNode(true);
    [c, ...c.querySelectorAll("[data-tour], [id]")].forEach((x) => { x.removeAttribute("data-tour"); x.removeAttribute("id"); });
    c.querySelectorAll(".w").forEach((w) => w.replaceWith(w.textContent));   // history keeps the words, not their timing
    c.classList.remove("typing");
    c.querySelectorAll(".after").forEach((x) => { x.classList.remove("after"); x.style.animationDelay = ""; });
    c.querySelector(".pulse")?.remove();   // a running clock means nothing once it is history
    box.append(c);
  });
  return box.innerHTML;
}

const worthKeeping = (html) => /class="(msg me|ticks)/.test(html);   // something was said, or something ran

function flush() {
  clearTimeout(hist.timer); hist.timer = 0;
  const html = snapshot();
  if (!worthKeeping(html || "")) return hist.saving;   // opened and left without a word: nothing to keep, but an earlier save may still be on its way
  const sent = fetch(`/api/history/${S.hsec}/${S.cid}`, { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ week_label: S.plan?.week_label || "", started: S.started, html }), keepalive: html.length < 60000 }).catch(() => {});
  return hist.saving = Promise.all([hist.saving, sent]);
}

new MutationObserver((muts) => {
  muts.forEach((m) => m.addedNodes.forEach((n) => { if (n.nodeType === 1 && n.parentNode === thread() && !n.dataset.seg) n.dataset.seg = S.cid || ""; }));
  if (S.cid && !hist.timer) hist.timer = setTimeout(flush, 4000);
}).observe(thread(), { childList: true, subtree: true, characterData: true });
addEventListener("pagehide", flush);

function cleanHtml(html) {
  const t = document.createElement("template");
  t.innerHTML = html;
  t.content.querySelectorAll("script, iframe, object, embed, link, style").forEach((n) => n.remove());
  t.content.querySelectorAll("*").forEach((n) => [...n.attributes].filter((a) => /^on/i.test(a.name)).forEach((a) => n.removeAttribute(a.name)));
  return t.content;
}

const when = (iso) => { const d = new Date(iso); return isNaN(d) ? "" : d.toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }); };

// The address says which chat is open, so a refresh comes back to it.
const remember = (slug) => history.replaceState(null, "", slug ? `/?section=${slug}&week=${S.week}` : "/");

async function reopen() {
  const q = new URLSearchParams(location.search), slug = q.get("section"), week = q.get("week");
  if (!slug || !S.plan || S.section) return;   // S.section: a running draft was already picked up
  if (week && week !== S.week && S.hello.weeks.some((w) => w.value === week)) { S.week = week; $("#week").value = week; await loadPlan(); }
  if (TOOLS.some((t) => t.slug === slug)) return openTool(slug);
  if (S.plan.sections.some((x) => x.slug === slug)) introduce(slug);
}

// Leaving a section and coming back the same day carries the same chat on. A chat is an earlier one only when it is from
// another day or another week's report, or from before the analyst pressed New chat (fresh).
function splitChats(chats, week, fresh, now = new Date()) {
  const same = (c) => c.week_label === week && new Date(c.started).toDateString() === now.toDateString() && !(fresh && new Date(c.started) < new Date(fresh));
  return { earlier: chats.filter((c) => !same(c)), today: chats.filter(same) };
}

function pastChat(c, live) {
  const body = el("li", { class: live ? "hist-body live" : "hist-body", inert: "" });
  body.append(cleanHtml(c.html));
  // a card that was posted over and over (a server that was down, a result written twice) is shown once
  [...body.children].forEach((n, i, all) => { if (i && n.textContent === all[i - 1].textContent) n.remove(); });
  return body;
}

async function beginSegment(slug) {
  $("#ask-chat").value = "";   // a suggested message belongs to the page it was made on
  remember(slug);
  const saved = flush();
  Object.assign(S, { cid: newId(), hsec: slug, started: new Date().toISOString() });
  const mine = S.cid, still = current();
  await saved;
  let got;
  try { got = await api(`/api/history/${slug}?exclude=${mine}`); } catch (err) {
    if (still() && S.cid === mine) fail(err);
    return;
  }
  const kept = got.conversations?.filter((c) => worthKeeping(c.html));
  if (!still() || S.cid !== mine || !kept?.length) return;
  const top = document.createDocumentFragment();
  const { earlier, today } = splitChats(kept, S.plan.week_label, sessionStorage.getItem("cwa-fresh"));
  earlier.forEach((c) => top.append(
    el("li", { class: "hist-sep" }, el("span", {}, `${c.week_label ? `Week ending ${c.week_label}` : "Earlier"} · ${when(c.started)}`)), pastChat(c)));
  if (earlier.length) {
    const began = new Date(today[0]?.started || S.started);
    top.append(el("li", { class: "hist-now" }, el("span", {}, `New chat starts here · today, ${began.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}`)));
  }
  // a visit where the analyst did nothing only repeats the card that is asked again below
  top.append(...today.map((c) => pastChat(c, true)).filter((b) => $(".msg.me, .answered", b)));
  [...top.children].forEach((n) => { n.dataset.seg = "hist"; });
  const t = thread(), keep = t.scrollHeight - t.scrollTop;
  t.prepend(top);
  t.scrollTop = t.scrollHeight - keep;   // stay where the analyst is; the history is above, one scroll away
}

const scoped = (slug) => { $("#ask-chat").placeholder = S.all ? 'Type an answer, or "skip", "draft", "download"…' : `Type an answer for ${title(slug)}, or "skip", "draft", "download"…`; };

// Pressing a section opens its chat and says what will happen; nothing is fetched or drafted until the analyst presses Start.
function introduce(slug) {
  stopPoll();
  Object.assign(S, { all: false, tool: null, convo: S.convo + 1, section: slug, active: null, queue: [], skipped: new Set(), extras: false });
  $("#home").hidden = true; $("#chat").hidden = false;
  flush(); thread().replaceChildren();
  drawRail(); scoped(slug); beginSegment(slug);
  const s = S.plan.sections.find((x) => x.slug === slug);
  if (s.who) thread().append(el("li", {}, banner(s.mine ? `${s.title} is assigned to you this week.` : `${s.who} is assigned ${s.title} this week.`, s.mine)));
  if (s.auto && !s.drafted) thread().append(el("li", {}, automatic(s)));
  const asks = s.needs.length ? `I need ${s.needs.length > 3 ? plural(s.needs.length, "thing") : s.needs.join(", ")} from you` : s.hint || "I need nothing from you";
  const intro = say(p(`${title(slug)}, week ending ${S.plan.week_label}. ${asks}.`),
    el("p", { class: "muted" }, `I read these myself: ${s.fetches.join("; ")}. ${s.needs.length || s.hint ? "Then I ask for the rest, one card at a time." : "If nothing is missing, it's then ready to draft."} Nothing starts until you send the message below.`));
  suggest(`Start ${title(slug)}`);
  comeBack(slug, intro);
}

// A section that needs nothing from the analyst drafts itself: says when, who is emailed the file, and how to do it by hand instead.
function automatic(s) {
  const to = s.auto.to.length ? `email the Word file to ${s.auto.to.join(", ")}` : "keep it here";
  return el("div", { class: "card" }, el("h3", {}, `${s.title} drafts itself`),
    p(`I draft it on ${s.auto.when} and ${to}. It only needs your review.`),
    p("You can also draft it now. If you do, your draft is the one kept for this week: the automatic draft and its email don't follow."),
    theirs(s.slug) ? null : el("div", { class: "actions" }, el("button", { type: "button", class: "ghost", onclick: () => start(s.slug) }, "Draft it myself now")));
}

// Drafting carries on when the analyst leaves, so opening the section again shows where it has got to.
async function comeBack(slug, intro) {
  const still = current();
  const got = await api(`/api/last/${S.week}/${slug}`).catch(() => null);
  if (!got || !still() || S.section !== slug) return;
  if (!got.id && !got.error && !got.result && !got.started) return;   // never begun: the intro stands
  intro.closest("li").remove();   // begun already: no "send Start" again
  typedUntil = 0;                 // and what follows doesn't wait for it
  suggest("");
  if (got.id) watch(got.id, slug, true);
  else if (got.error) problem(got.error);
  else if (got.result) { result(slug, got.result, true); lookInInbox(slug, got.result, still); }
  else resume(slug);
}

// An edited version may have been emailed since the last look, so opening the section looks again and says so if one has.
// It runs behind the chat with no line of its own: the analyst has nothing to wait for, a result only shows if a file came.
async function lookInInbox(slug, was, still) {
  if (!S.hello?.inbox) return;
  const got = await api(`/api/inbox/${S.week}`, { quiet: true }).then((r) => r.looked && api(`/api/last/${S.week}/${slug}`, { quiet: true })).catch(() => null);
  if (!still() || !got?.result?.final || got.result.final.id === was.final?.id) return;
  result(slug, got.result, true);
  loadPlan();
}

// Back to the next thing still owed, without starting over. Someone else's section is only read: preparing it would change it.
async function resume(slug) {
  const still = current();
  const wait = working("Checking what has come in since");
  say(p(`${title(slug)}, week ending ${S.plan.week_label}. Picking up where this was left. Earlier messages are above.`), wait.line);
  let got;
  S.fetching = S.convo;
  try { got = await api(theirs(slug) ? `/api/asks/${S.week}/${slug}` : `/api/prepare/${S.week}/${slug}`, { method: theirs(slug) ? "GET" : "POST", quiet: true }); }
  catch (err) { if (still()) { S.fetching = 0; fail(err); } return; }
  finally { wait.stop(); }
  if (!still()) return;
  S.fetching = 0;
  got.problems?.forEach(problem);
  take(got);
  nextAsk(true);
}

// Words the analyst can send as they are (or change): the message box is filled in, never the conversation.
function suggest(text) { const i = $("#ask-chat"); i.value = text; i.focus(); i.select(); }

// A section's chat is for that section alone. Only "Draft them all" (S.all) walks from one section to the next, and only the
// home screen's message box or the rail start another section.
async function start(slug, quiet = false, chain = false) {
  stopPoll();
  document.querySelectorAll(".intro").forEach((n) => n.remove());
  if (!chain) S.all = false;
  // a new segment unless this continues the chat already open for this section (the intro's Start, or a command typed in it)
  if (!quiet || S.hsec !== slug || !S.cid) { if (!quiet) { flush(); thread().replaceChildren(); } beginSegment(slug); }
  S.convo++;
  scoped(slug);
  const still = current();
  Object.assign(S, { tool: null, section: slug, active: null, skipped: new Set(), extras: false });
  $("#home").hidden = true; $("#chat").hidden = false;
  drawRail();
  const s = S.plan.sections.find((x) => x.slug === slug);
  const b = say(p(`On it. ${title(slug)} for the week ending ${S.plan.week_label}. First I'll get what I can on my own.`), tracker(0));
  const ticks = el("ul", { class: "ticks" }, s.fetches.map((f) => el("li", {}, el("span", { class: "spin", "aria-hidden": "true" }), f)));
  b.append(ticks);
  let got;
  S.fetching = S.convo;
  try {
    got = await api(`/api/prepare/${S.week}/${slug}`, { method: "POST", quiet: true });
  } catch (err) { if (still()) { S.fetching = 0; ticks.remove(); fail(err); } return; }
  if (!still()) return;
  S.fetching = 0;
  if (!got.done.length) ticks.replaceWith(p(`I'll read these while I draft: ${s.fetches.join("; ")}.`));
  else ticks.replaceChildren(...got.done.map((d) => el("li", {}, el("span", { class: "ok", "aria-hidden": "true" }, "✓"), d.label)));
  if (got.in_place.length) b.append(p(`Already here: ${got.in_place.join(", ")}.`));
  got.problems.forEach(problem);
  take(got);
  nextAsk(true);
}

function take(got) { S.asks = got.asks; S.optional = got.optional; }

async function refreshAsks(still = current()) {
  try {
    const got = await api(`/api/asks/${S.week}/${S.section}`);
    if (still()) take(got);
  } catch (err) { if (still()) fail(err); }
  return still();
}

function pending() {
  const list = S.extras ? S.optional : S.asks;
  return list.filter((a) => !S.skipped.has(askKey(a)));
}
const askKey = (a) => `${a.kind}:${a.key || a.label}`;

function nextAsk(first = false) {
  if (S.activeBox) { S.activeBox.inert = true; S.activeBox.classList.add("answered"); S.activeBox = null; }
  const left = pending().filter((a) => S.extras || a.required || a.lead || a.kind === "snips");
  S.active = left[0] || null;
  if (!S.active) return readyCard();
  if (first) {
    const n = left.filter((a) => a.required).length;
    say(p(n > 1 ? `There are ${n} things only you can give me, one card at a time. Say “skip” to leave one for later, or “skip the rest”.`
            : n ? "There's one thing only you can give me. Say “skip” to leave it out."
            : "Before I draft, one optional step."), tracker(1));
  }
  askCard(S.active);
}

// Charts the tool couldn't draw: asked for one at a time, each optional. An uploaded one goes into the Word file.
async function chartAsk(slug, skipped = new Set(), then = () => {}) {
  const still = current(), week = S.week;
  let got;
  try { got = await api(`/api/charts/${week}/${slug}`); } catch (err) { if (still()) { fail(err); then(); } return; }
  if (!still()) return;
  const left = got.charts.filter((c) => c.state === "needed" && !skipped.has(c.key));
  if (!left.length) {
    if (S.active?.chart) S.active = null;
    if (skipped.size) say(p("That's all the charts. Any you skipped show as “Chart to add” in the Word file."));
    return then(skipped.size);
  }
  const c = left[0];
  const drawn = got.charts.filter((x) => x.state === "drawn").length;
  const skipRest = () => { left.forEach((x) => skipped.add(x.key)); chartAsk(slug, skipped, then); };
  const a = { kind: "upload", chart: true, skipRest, key: `chart-${c.key}`, label: `${c.title} chart`, accept: ".png,.jpg,.jpeg", limit: "up to 5 MB",
    skip: () => { say(p(`Skipped the ${c.title} chart.`)); chartAsk(slug, skipped.add(c.key), then); },
    send: async (files) => {
      const f = files[0];
      me(f.name);
      try { await api(`/api/charts/${week}/${c.key}`, { method: "PUT", body: f }); } catch (err) { if (still()) fail(err); return; }
      if (still()) { say(p(`Got it. The ${c.title} chart will be in the Word file.`)); chartAsk(slug, skipped, then); }
    } };
  S.active = a;
  say(el("div", { class: "card" }, el("h3", {}, a.label),
    p(`I couldn't draw this one${left.length > 1 ? `, and ${left.length - 1} more after it` : ""}. Send the team's image, or say “skip”.`),
    uploadZone(a), el("div", { class: "actions" }, el("button", { type: "button", class: "ghost", onclick: a.skip }, "Skip this chart"),
      left.length > 1 ? el("button", { type: "button", class: "ghost", onclick: skipRest }, "Skip all the charts") : null)));
}

function skipActive() {
  if (S.active?.skip) return S.active.skip();
  if (!S.active) return say(p("There's nothing waiting for an answer. Say “draft” when you're ready."));
  S.skipped.add(askKey(S.active));
  say(p(`Skipped ${S.active.label}. ${S.active.required ? "The draft will mark it missing unless you come back to it." : ""}`));
  nextAsk();
}

// Everything still waiting is left at once, so thirteen optional extras never take thirteen presses.
function skipRest() {
  if (S.active?.skipRest) return S.active.skipRest();
  if (!S.active) return skipActive();
  const left = pending();
  left.forEach((a) => S.skipped.add(askKey(a)));
  say(p(`Skipped ${left.length > 3 ? `the other ${left.length}` : left.map((a) => a.label).join(", ")}.`));
  nextAsk();
}

function askButtons(...extra) {
  return el("div", { class: "actions" }, ...extra, el("button", { type: "button", class: "ghost", onclick: skipActive }, "Skip for now"),
    pending().length > 1 ? el("button", { type: "button", class: "ghost", onclick: skipRest }, "Skip the rest") : null);
}

// A long explanation shows its first sentence; the rest is one press away.
function helpText(text) {
  const first = text.length > 220 && /^.{40,}?[.!?](?=\s)/s.exec(text)?.[0];
  return first ? [p(first), el("details", { class: "more" }, el("summary", {}, "More about this"), p(text.slice(first.length).trim()))] : p(text);
}

function askCard(a) {
  const head = [el("h3", {}, a.label), a.why ? el("p", { class: "why" }, cap(a.why)) : null,
    a.help ? helpText(a.help) : null, a.source ? el("p", { class: "src" }, `Where the team reads it: ${a.source}${a.used_in ? ` · used in ${a.used_in}` : ""}`) : null];
  const box = el("div", { class: "card" }, ...head);
  if (a.kind === "upload") box.append(uploadZone(a), askButtons());
  else if (a.kind === "topic") box.append(el("p", { class: "src" }, "Type it in the message box below."));
  else if (a.kind === "confirm") box.append(confirmBody(a));
  else if (a.kind === "field") box.append(fieldBody(a));
  else if (a.kind === "table") box.append(a.mode === "paste" ? pasteBody(a) : gridBody(a));
  else if (a.kind === "snips") box.append(snipBody(a));
  say(box);
  document.querySelectorAll("[data-tour=ask]").forEach((n) => n.removeAttribute("data-tour"));
  box.dataset.tour = "ask";
  S.activeBox = box;
  box.querySelector("input:not([type=file]), textarea")?.focus();
}
const cap = (t) => t.charAt(0).toUpperCase() + t.slice(1) + (/[.!?]$/.test(t) ? "" : ".");

function uploadZone(a) {
  const zone = el("div", { class: "drop" }, `Drop ${a.multiple ? "the files" : "the file"} here, or `,
    el("button", { type: "button", class: "ghost", onclick: () => pick(a) }, "choose " + (a.multiple ? "files" : "a file")),
    el("div", { class: "fine" }, `${a.accept.split(",").map((x) => x.slice(1).toUpperCase()).join(", ")} · ${a.limit || "up to 30 MB"}`));
  zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("over"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("over"));
  zone.addEventListener("drop", (e) => { e.preventDefault(); zone.classList.remove("over"); sendFiles(a, [...e.dataTransfer.files]); });
  return zone;
}

function pick(a) {
  const input = $("#picker");
  input.accept = a.accept || ".png,.jpg,.jpeg,.webp,.pdf"; input.multiple = !!a.multiple;
  input.onchange = () => { sendFiles(a, [...input.files]); input.value = ""; };
  input.click();
}

async function sendFiles(a, files) {
  if (!files.length) return;
  if (a.send) return a.send(files);
  const wrong = files.filter((f) => a.accept && !f.name.toLowerCase().endsWith(a.accept));
  if (wrong.length) {
    return problem({ title: `${wrong[0].name} isn't a ${a.accept.slice(1).toUpperCase()} file`, tone: "warn",
      why: `${a.label} comes as ${a.accept.slice(1).toUpperCase()}, so I didn't send this one.`,
      fix: ["Check you picked the right file.", "Send it again."], actions: [{ label: "Choose again", do: `upload:${a.key}` }] });
  }
  const still = current();
  me(files.map((f) => f.name).join(", "));
  const wait = working(`Reading ${plural(files.length, "file")}`), b = say(wait.line);
  let kept = 0;
  for (const f of files) {
    try {
      const got = await api(`/api/upload/${S.week}/${a.key}?filename=${encodeURIComponent(f.name)}`, { method: "POST", body: f, quiet: true });
      kept++;
      if (got.note && still()) problem({ title: `${f.name}: check the date`, why: got.note, tone: "warn", fix: ["If it's the wrong week, send this week's file."] });
    } catch (err) { if (still()) fail(err); }
  }
  wait.stop();
  if (!still()) return;
  b.replaceChildren(p(kept ? `Got it: ${plural(kept, "file")} kept for ${a.label}.` : "Nothing was kept."));
  if (await refreshAsks(still)) nextAsk();
}

// A chat command caught at the end of text that prints as typed ("...on 18th December. redraft") is dropped, and said.
const leftOut = (saved) => saved.left_out ? ` I left out “${saved.left_out}” at the end, as that reads as an instruction to me.` : "";

async function saveForm(changes, done) {
  const still = current();
  let saved;
  try {
    saved = await api(`/api/form/${S.week}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(changes) });
  } catch (err) { if (still()) fail(err); return; }
  if (!still()) return;
  say(p(`${done}${saved.placed ? " It is in the draft now." : ""}${leftOut(saved)}`));
  if (await refreshAsks(still)) nextAsk();
}

function confirmBody(a) {
  const list = el("ul", { class: "ticks" }, a.items.map((i) => el("li", {}, el("span", { class: "wait" }, "•"),
    el("span", {}, el("b", {}, i.label), i.value ? ` ${i.value}` : "", el("br"), el("small", {}, i.why)))));
  return el("div", {}, p("I carried these from last week. Nothing uses them until you confirm them."), list,
    askButtons(el("button", { type: "button", class: "primary", onclick: () => confirmAll(a) }, "Confirm all")));
}
const confirmAll = (a) => saveForm({ confirm: a.items.map((i) => i.key) }, `Confirmed ${plural(a.items.length, "value")}.`);

const typedValue = (a, v) => (a.note ? { notes: { [a.key]: v } } : { fields: { [a.key]: v } });

function fieldBody(a) {
  const type = a.input === "date" ? "date" : "text";
  const input = el("input", { type, id: `f-${a.key}`, inputmode: a.input === "number" ? "decimal" : false,
    placeholder: a.min != null ? `${a.min} to ${a.max}` : a.note ? a.example : "" });
  const save = () => /^skip$/i.test(input.value.trim()) ? skipActive() : input.value.trim() ? saveForm(typedValue(a, input.value.trim()), `Saved ${a.label}: ${input.value.trim()}${a.unit || ""}.`)
    : problem({ title: "That's empty", tone: "warn", why: `I need a value for ${a.label}.`, fix: ["Type it, or say “skip”."] });
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); save(); } });
  return el("div", {}, el("div", { class: "field" }, el("label", { class: "sr-only", for: `f-${a.key}` }, a.label), input,
    a.unit ? el("span", {}, a.unit) : null), askButtons(el("button", { type: "button", class: "primary", onclick: save }, "Save")));
}

function pasteBody(a) {
  const ta = el("textarea", { id: `t-${a.key}`, placeholder: a.example ? `One row a line, like:\n${a.example}` : "Paste the rows here" });
  return el("div", {}, el("label", { class: "sr-only", for: `t-${a.key}` }, a.label), ta,
    askButtons(el("button", { type: "button", class: "primary", onclick: () => ta.value.trim()
      ? saveForm({ tables: { [a.key]: { text: ta.value } } }, `Saved the ${a.label}.`)
      : problem({ title: "Nothing pasted", tone: "warn", why: "The box is empty.", fix: ["Paste the rows, or say “skip”."] }) }, "Save rows")));
}

function gridBody(a) {
  const fixed = (a.fixed_rows || []).map((r) => [r.key, r.label]);
  const rows = fixed.length ? fixed : [["", ""], ["", ""], ["", ""]];
  const body = el("tbody", {}, rows.map(([key, label]) => gridRow(a, key, label)));
  const add = fixed.length ? null : el("button", { type: "button", class: "ghost", onclick: () => body.append(gridRow(a, "", "")) }, "Add a row");
  const save = () => {
    const out = [...body.rows].map((tr) => {
      const r = tr.dataset.row ? { row: tr.dataset.row } : {};
      tr.querySelectorAll("input").forEach((i) => { if (i.value.trim()) r[i.name] = i.value.trim(); });
      return r;
    }).filter((r) => Object.keys(r).length > (r.row ? 1 : 0));
    if (!out.length) return problem({ title: "The table is empty", tone: "warn", why: "No cell was filled in.", fix: ["Fill in a row, or say “skip”."] });
    saveForm({ tables: { [a.key]: { rows: out } } }, `Saved ${plural(out.length, "row")} of ${a.label}.`);
  };
  return el("div", {}, el("table", { class: "grid" },
    el("thead", {}, el("tr", {}, fixed.length ? el("th", {}, "") : null, a.columns.map((c) => el("th", { scope: "col" }, c.label + (c.unit ? ` (${c.unit})` : ""))))), body),
    askButtons(el("button", { type: "button", class: "primary", onclick: save }, "Save table"), add));
}
function gridRow(a, key, label) {
  return el("tr", { "data-row": key || false }, key ? el("th", { scope: "row" }, label) : null,
    a.columns.map((c) => el("td", {}, el("input", { name: c.key, "aria-label": `${label ? label + ", " : ""}${c.label}`, type: c.kind === "date" ? "date" : "text" }))));
}

function snipBody(a) {
  const list = el("ul", { class: "ticks" }, a.sectors.map((s) => el("li", {},
    el("span", { class: s.confirmed ? "ok" : "wait" }, s.confirmed ? "✓" : "•"),
    el("span", { style: "flex:1" }, el("b", {}, s.sector), " ", el("small", {}, s.uploaded ? `${s.uploaded} uploaded, ${s.confirmed} confirmed` : "no snip: left out of the draft")),
    el("button", { type: "button", class: "ghost", onclick: () => pickSnip(s.sector, s.id) }, "Add snip"))));
  return el("div", {},
    p("Send me the news snips for each sector you want written up. A sector with no snip is left out, so add only what you have."),
    a.can_read ? null : el("p", { class: "src" }, "This assistant is on the local model, so I keep your snips but can't draft Real Estate until it runs on Bedrock."),
    list, el("div", { class: "actions" }, el("button", { type: "button", class: "primary", onclick: () => { S.skipped.add(askKey(a)); nextAsk(); } }, "Done with snips")));
}

async function pickSnip(label, id) {
  const input = $("#picker");
  input.accept = ".png,.jpg,.jpeg,.webp,.pdf"; input.multiple = false;
  input.onchange = async () => {
    const f = input.files[0]; input.value = "";
    if (!f) return;
    me(`${f.name} (${label})`);
    const wait = working("Reading the snip"), b = say(wait.line);
    try {
      const got = await api(`/api/snip/${S.week}/${id}?filename=${encodeURIComponent(f.name)}`, { method: "POST", body: f, quiet: true });
      b.replaceChildren(p(got.note || "Here's what I read. Check it against the snip:"));
      if (got.text) {
        b.append(el("blockquote", { style: "white-space:pre-wrap;margin:6px 0;color:var(--body)" }, got.text),
          el("div", { class: "actions" }, el("button", { type: "button", class: "primary", onclick: async (e) => {
            try { await api(`/api/snip/${S.week}/${got.hash}/confirm`, { method: "POST" }); e.target.disabled = true; say(p(`Confirmed. ${label} will be written from it.`)); }
            catch (err) { fail(err); } } }, "That's right, use it")));
      }
    } catch (err) { b.closest("li").remove(); fail(err); } finally { wait.stop(); }
  };
  input.click();
}

function readyCard() {
  if (S.plan.sections.find((s) => s.slug === S.section)?.blocked) return say(p(`Anything you sent is kept. I can't draft ${title(S.section)} until this assistant runs on Bedrock.`));
  const skipped = S.asks.filter((a) => a.required && S.skipped.has(askKey(a)));
  const extras = S.optional.filter((a) => !S.skipped.has(askKey(a)));
  say(el("div", { class: "card" }, el("h3", {}, skipped.length ? "Ready, with gaps" : "Everything I need is in"),
    skipped.length ? p(`You skipped ${skipped.map((a) => a.label).join(", ")}. I'll draft anyway and mark those parts missing.`) : null, p("Send “Draft it” when you're ready."), tracker(2),
    el("div", { class: "actions" },
      !S.extras && extras.length ? el("button", { type: "button", class: "ghost", onclick: () => { S.extras = true; nextAsk(); } }, `Add optional extras (${extras.length})`) : null,
      skipped.length ? el("button", { type: "button", class: "ghost", onclick: () => { S.skipped.clear(); S.extras = false; nextAsk(); } }, "Go back to what I skipped") : null)));
  offerLink();
  suggest("Draft it");
}

// ---------- drafting ------------------------------------------------------------------------------------------------------

const START = { source_started: "Reading", piece_started: "Writing", check_started: "Checking", sources_looking: "Looking for sources:" };
const END = { source_finished: "ok", piece_finished: "ok", check_finished: "ok", source_failed: "bad", sources_found: "ok" };

async function draft(slug = S.section) {
  if (slug !== S.section) return start(slug).then(() => {});
  // started now, the draft would miss whatever is about to be asked for
  if (S.fetching === S.convo) return say(p("I'm still reading what I can. I'll ask for anything missing as soon as that's done, then we can draft."));
  $("#ask-chat").value = "";   // the “Draft it” waiting there has been acted on
  let got;
  try {
    got = await api(`/api/draft/${S.week}/${slug}`, { method: "POST" });
  } catch (err) { return fail(err); }
  if (got.queued) say(p(`Every drafting seat is busy, so ${title(slug)} is waiting its turn (${got.position} in the queue). It starts by itself.`));
  if (got.already && S.poll && S.watching === got.id) return say(p(`${title(slug)} is still drafting. Its steps are above, and the result will appear here.`));
  if (got.files?.length) say(p(`I'm using the files already here: ${got.files.join(", ")}.`));
  watch(got.id, slug, got.already);
}

// One line per source, part or figure, however many events it has: a part is worked out, then checked, and both are the same
// line. A part left out keeps its reason; the check that follows never turns it into a tick.
function stepRow(rows, ev, at) {
  if (ev.kind === "run_started" || ev.kind === "run_finished") return null;
  let row = rows.get(ev.label);
  if (START[ev.kind]) {
    if (!row) rows.set(ev.label, row = { label: ev.label, verb: START[ev.kind], state: "open", detail: "", at });
    return row;
  }
  if (!row) rows.set(ev.label, row = { label: ev.label, state: "", detail: "", at });
  if (row.state === "skipped") return row;
  row.state = END[ev.kind] || { part_skipped: "skipped", run_failed: "bad" }[ev.kind] || "note";
  row.detail = ev.detail || row.detail;
  if (ev.kind === "piece_finished" && ev.detail) rows.set(ev.detail, row);   // its check is labelled with the headline
  return row;
}

// Follows one draft; also used after a reload, when the page finds a draft still running.
function watch(id, slug, resumed = false) {
  stopPoll();
  S.watching = id;
  const lines = el("ul", { class: "ticks" });
  const pulse = el("p", { class: "pulse", role: "status" });
  const local = S.hello?.provider === "local";
  const b = say(p(resumed ? `${title(slug)} is still drafting. Here is where it has got to:` : `Drafting ${title(slug)}. Each step shows here as it happens.`), tracker(2), lines, pulse,
    local ? el("p", { class: "src" }, `${S.hello.model} runs on this computer's processor, so each written piece can take 5 to 10 minutes. Tables and checks are quick. You can leave this open and come back.`) : null);
  const rows = new Map();
  let began = Date.now(), lastAt = Date.now(), lastWhat = "Starting";
  const beat = () => {
    const now = Date.now();
    rows.forEach((r) => { const t = r.state === "open" && r.li.querySelector(".took"); if (t) t.textContent = ` ${mmss(now - r.at)}`; });
    pulse.replaceChildren(el("span", { class: "spin", "aria-hidden": "true" }),
      ` Still working · ${mmss(now - began)} so far · ${lastWhat}, ${mmss(now - lastAt)} ago`);
  };
  beat();
  S.clock = setInterval(beat, 1000);
  let after = 0;
  const still = current();
  let busy = false, over = false;   // a slow reply must not let the next tick start while this one is open, or the finished card is written once per tick
  const step = async () => {
    let got;
    try { got = await api(`/api/draft/${id}?after=${after}`, { quiet: true }); } catch (err) { if (still()) { stopPoll(); fail(err); } return; }
    if (!still()) return;
    for (const ev of got.events) {
      after = ev.seq;
      began = Math.min(began, Date.parse(ev.at) || began);   // the draft's own start, not when this page began watching
      lastAt = Date.parse(ev.at) || Date.now();
      lastWhat = `${(START[ev.kind] || "Done:")} ${ev.label}`.slice(0, 80);
      const row = stepRow(rows, ev, lastAt);
      if (!row) continue;
      if (!row.li) lines.append(row.li = el("li"));
      row.li.replaceChildren(...(row.state === "open"
        ? [el("span", { class: "spin", "aria-hidden": "true" }), `${row.verb} ${row.label}`, el("small", { class: "took" })]
        : [el("span", { class: row.state === "ok" || row.state === "bad" ? row.state : "wait" }, { ok: "✓", bad: "✗" }[row.state] || "•"), row.label,
           row.detail ? el("small", {}, ` ${row.detail}`) : ""]));
    }
    scrollDown();
    if (got.state === "queued") {
      lastWhat = got.ahead ? `Waiting for a free seat, ${got.ahead} ahead` : "Waiting for a free seat, you are next"; lastAt = Date.now();
      return;
    }
    if (got.state === "drafting") return;
    over = true;
    stopPoll();
    pulse.remove();
    rows.forEach((r) => r.li.querySelector(".spin")?.remove());
    b.querySelector(".steps").replaceWith(tracker(got.state === "done" ? 4 : 2));
    if (got.state === "done") result(slug, got.result); else problem(got.error);
    loadPlan();
  };
  const tick = async () => {
    if (busy || over) return;
    busy = true;
    try { await step(); } finally { busy = false; }
  };
  S.poll = setInterval(tick, 1200);
  tick();
}
function stopPoll() { clearInterval(S.poll); clearInterval(S.clock); S.poll = S.clock = null; }
const mmss = (ms) => { const t = Math.max(0, Math.round(ms / 1000)); return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`; };

const messages = (name, rows, open, note = "") => rows.length ? el("details", { open }, el("summary", {}, `${name} (${rows.length})`), note ? p(note) : null,
  el("ul", {}, rows.map((m) => el("li", {}, m.ref ? el("b", {}, m.ref) : null, m.ref && m.why ? ": " : "", m.why)))) : null;

function result(slug, r, back = false) {
  const c = r.counts;
  const href = `/api/download/${S.week}/${slug}`;
  document.querySelectorAll("[data-tour=result], [data-tour=version], [data-tour=download]").forEach((n) => n.removeAttribute("data-tour"));
  document.querySelectorAll(".settle").forEach((n) => { n.disabled = true; });   // an older card's buttons are about an older version
  const box = el("div", { class: "card", "data-tour": "result" },
    r.dev ? el("div", { class: "devband" }, "DEV MODE: drafted with the local model. NOT FOR CIRCULATION.") : null,
    el("h3", {}, `${title(slug)} is ${r.decision ? `${r.decision}${r.by ? ` by ${r.by}` : ""}` : back ? "drafted and waiting for your review" : "drafted"}`), tracker(r.decision === "approved" ? 5 : 4),
    r.automatic && !r.decision ? p("I drafted this one automatically. Say “redraft” to make a new draft yourself.") : null,
    el("div", { class: "stats" },
      el("div", { class: "stat ok" }, el("b", {}, c.clean), "matched their sources"),
      el("div", { class: "stat flag" }, el("b", {}, r.groups.fix.length), "to fix before approving"),
      el("div", { class: "stat eye" }, el("b", {}, r.groups.look.length), "for a quick look")),
    messages("Fix before approving", r.groups.fix, !r.decision),
    messages("Quick look", r.groups.look, !r.decision),
    messages("For information", r.groups.info, false, "Nothing to do here. These are routine, or already answered."),
    r.to_check.length ? el("details", {}, el("summary", {}, `Figures with one source (${c.not_auto_verified})`),
      p("Nothing is wrong with these. Each rests on a typed figure, the workbook or a web page, with nothing separate to confirm it against, so spot-check the main ones."),
      el("ul", {}, r.to_check.map((t) => el("li", {}, el("b", {}, t.part), t.rows.length ? `: ${t.rows.join("; ")}` : t.count > 1 ? `: ${t.count} figures or rows` : "")))) : null,
    r.final ? versionIn(r.final) : null,
    el("div", { class: "actions" },
      el("a", { class: "primary", "data-tour": "download", href, download: "", style: "text-decoration:none", onclick: (e) => checkDownload(e, href) },
        r.final ? "Download the edited version" : r.decision === "approved" ? "Download" : "Download unapproved draft"),
      r.final ? el("a", { class: "ghost", href: `${href}?draft=true`, download: "", style: "text-decoration:none", onclick: (e) => checkDownload(e, `${href}?draft=true`) }, "Download my draft") : null,
      r.decision ? null : approveButton(slug, r.final)));
  say(box);
  if (r.handed && !r.decision) say(...unsettled(slug, r.handed));
  if (r.late?.length) problem({ title: "New files or figures came in after this draft", tone: "warn", why: `This draft was made without the latest ${r.late.join(" and ")}.`,
    fix: ["Redraft to use what came in. Anything you changed or answered in this draft is not carried over."], actions: [{ label: "Redraft", do: `draft:${slug}` }] });
  else if (r.without?.length) problem({ title: "Drafted without a file", tone: "warn", why: `I still don't have: ${r.without.join("; ")}. The parts that need it are missing or rest on fewer checks.`,
    fix: ["Send it here, then say “Draft it”."], actions: [{ label: "Send it now", do: "prepare" }] });
  const next = S.queue.shift();
  if (next) { say(p(`Next up: ${title(next)}.`)); start(next, true, true); return; }
  if (S.all) say(p("That's every section drafted. Say “download the whole report” for all of them in one Word file."));
  if (r.decision) return say(p(r.decision === "approved" ? "Nothing is left to do here. Say “redraft” only if something has changed." : "Say “redraft” when you want a new one."));
  const review = () => {
    say(p(`Shall we go through it? Send “Review” and I'll take you through what needs you, most urgent first, then you approve or reject.${back ? " To send a chart I couldn't draw, say “add charts”." : ""}`));
    suggest("Review");
  };
  if (back) review(); else chartAsk(slug, new Set(), review);   // one question at a time: the charts, then the review
}

const CHANGED = { changed: "Changed", added: "Added", removed: "Removed", moved: "Moved" };

// Whose edited file stands for the section, when it came, and what it changed in the tool's draft.
function versionIn(f) {
  const when = new Date(f.at).toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  return el("div", { "data-tour": "version" },
    el("p", {}, el("b", {}, "Edited version in: "), `${f.name}, ${f.how === "emailed" ? "emailed" : "sent here"}${f.who ? ` by ${f.who}` : ""}, ${when}. The newest one sent is the one kept.`),
    el("details", {}, el("summary", {}, `What it changed in my draft (${f.changes.length}${f.counts.figures ? `, ${plural(f.counts.figures, "figure")}` : ""})`),
      el("ul", {}, f.changes.map((c) => el("li", {}, el("b", {}, CHANGED[c.kind]), c.figures ? " (a figure)" : "",
        c.before ? el("div", {}, el("small", {}, "Before: "), c.before) : null, c.after && c.kind !== "moved" ? el("div", {}, el("small", {}, "After: "), c.after) : null)))));
}

const approveButton = (slug, final) => el("button", { type: "button", class: "ghost settle", onclick: () => S.section === slug && approveNow() }, final ? "Approve this version" : "Approve as is");

// Approving straight from the card: the same check for unanswered flags as at the end of a review.
async function approveNow() {
  const still = current();
  if (!reviewing()) {
    let data;
    try { data = await api(reviewUrl()); } catch (err) { if (still()) fail(err); return; }
    if (!still()) return;
    if (data.decision) return say(p(`This draft was already ${data.decision}.`));
    S.review = { section: S.section, week: S.week, data, passed: new Set(), warned: false, item: null };
  }
  return reviewDecide("approved");
}

// A draft that left the tool is not approved by that: what to do depends on whether it was edited.
function unsettled(slug, how) {
  return [p(`${how === "emailed" ? "Emailed" : "Downloaded"}, not approved yet. If you use it as it is, press Approve as is. `
      + (S.hello?.inbox ? "If you edit it, just email your Word file to the team as usual: I pick it up from there." : "If you edit it, upload your version here.")),
    el("div", { class: "actions" }, approveButton(slug), el("button", { type: "button", class: "ghost settle", onclick: () => S.section === slug && pickEdited() },
      S.hello?.inbox ? "Not emailed? Upload my version" : "Upload my edited version"))];
}

const pickEdited = () => pick({ key: "edited", accept: ".docx", send: (files) => sendEdited(files[0]) });

async function sendEdited(file, sure = false) {
  const still = current(), slug = S.section;
  S.editedFile = { file, slug, week: S.week };
  if (!sure) me(file.name);
  let got;
  try { got = await api(`/api/final/${S.week}/${slug}?filename=${encodeURIComponent(file.name)}${sure ? "&sure=true" : ""}`, { method: "POST", body: file }); }
  catch (err) { if (still()) fail(err); return; }
  if (!still()) return;
  toast("Saved as the final version");
  result(slug, got.result, true);
  loadPlan();
}

// A refused download comes back as JSON; check first so the analyst sees a card, not a broken file.
async function checkDownload(e, href) {
  e.preventDefault();
  try {
    const res = await api(href);
    const blob = await res.blob();
    const sent = res.headers.get("content-disposition") || "", spaced = /filename\*=utf-8''([^;]+)/i.exec(sent)?.[1];   // how a name with spaces comes
    const name = spaced ? decodeURIComponent(spaced) : /filename="?([^";]+)/.exec(sent)?.[1] || "cytonn-weekly.docx";
    const a = el("a", { href: URL.createObjectURL(blob), download: name });
    document.body.append(a); a.click(); a.remove();
    toast(`Downloaded ${name}`);
    say(p(`Downloaded ${name}. Review it before it goes anywhere.`));
    const apart = (res.headers.get("x-edited-sections") || "").split(",").map((s) => s.trim()).filter(Boolean);
    if (apart.length) problem({ title: "Edited versions are not in this file", tone: "warn", why: `The whole report is made from my own drafts. The team sent an edited version of ${apart.map(title).join(" and ")}.`,
      fix: ["Download those sections on their own and use them in place of mine."] });
    if (res.headers.get("x-not-approved")) { const slug = href.split("/").pop(); say(...unsettled(slug, "downloaded")); loadPlan(); }
  } catch (err) { fail(err); }
}

function doAll() {
  const order = S.plan.sections.filter((s) => !s.blocked).sort((a, b) => (a.drafted - b.drafted) || (a.needs.length - b.needs.length)).map((s) => s.slug);
  const out = S.plan.sections.filter((s) => s.blocked).map((s) => s.title);
  thread().replaceChildren();
  $("#home").hidden = true; $("#chat").hidden = false;
  say(p(`Here's the order: ${order.map(title).join(", then ")}. I'll stop only when I need something from you.${out.length ? ` I'm leaving out ${out.join(" and ")}, which the local model can't draft.` : ""}`));
  S.queue = order.slice(1);
  S.all = true;
  start(order[0], true, true);
}

// ---------- the message box -------------------------------------------------------------------------------------------------

const INTENTS = [
  [/\bfocus\b/i, "focus"],
  [/\b(fixed|income|fi|bonds?|bills?|t-?bill|cbk)\b/i, "fixed_income"],
  [/\b(equit\w*|nse|stocks?|shares?|nasi)\b/i, "equities"],
  [/\b(digital|payments?|dp|visa|mastercard|paypal)\b/i, "digital_payments"],
  [/\b(real|estate|re|reits?|property|housing)\b/i, "real_estate"],
];

async function heard(text) {
  const t = text.trim();
  if (!t) return;
  const fromHome = $("#chat").hidden;
  if (fromHome) S.all = false;
  if ($("#chat").hidden) { $("#home").hidden = true; $("#chat").hidden = false; thread().replaceChildren(); }
  if (S.tool && !fromHome) return S.tool === "mmf" ? mmfHeard(t) : noticeHeard(t);
  const tool = fromHome && [["mmf", /\b(mmf|money market|fund ranking|ranking)\b/i], ["tbill", /\bt[- ]?bills?\b/i], ["tbond", /\bt[- ]?bonds?\b/i]].find(([, re]) => re.test(t));
  if (tool) { me(t); return openTool(tool[0], true); }
  const a = S.active;
  const inSection = S.section && !fromHome;
  if (inSection && noteHeard(t)) return;
  if (inSection && reviewing() && reviewHeard(t)) return;
  if (inSection && S.link?.section === S.section && /^\d+$/.test(t)) {
    me(t);
    const piece = S.link.pieces[Number(t) - 1];
    return piece ? sendLink(piece.subject) : say(p("That number isn't on the list. Type one of the numbers above."));
  }
  if (inSection && /^https?:\/\/\S+$/i.test(t)) { me(t); return addLink(t); }
  if (inSection && /^add (the )?charts?\b/i.test(t)) { me(t); return chartAsk(S.section, new Set(), (skipped) => { if (!skipped) say(p("No chart is waiting for an image.")); }); }
  if (inSection && /^review\b/i.test(t)) { me(t); return reviewOpen(); }
  if (inSection && /^approve\b/i.test(t)) { me(t); return approveNow(); }
  if (inSection && /^redraft\b/i.test(t)) { me(t); return draft(); }
  if (inSection && S.section === "focus" && /^topic\b/i.test(t)) { me(t); return saveTopic(t.replace(/^topic\b[\s:]*/i, "")); }
  if (a && a.kind === "topic" && !/^(skip|help|download)\b/i.test(t)) { me(t); return saveTopic(t); }
  if (a && a.kind === "field" && !/^(skip|draft|help|download)\b/i.test(t)) {
    me(t); return saveForm(typedValue(a, t), `Saved ${a.label}: ${t}${a.unit || ""}.`);
  }
  if (a && a.kind === "table" && a.mode === "paste" && t.includes("\n")) { me(t); return saveForm({ tables: { [a.key]: { text: t } } }, `Saved the ${a.label}.`); }
  me(t);
  if (/^skip (all|every|the rest|them all|the others)/i.test(t)) return skipRest();
  if (/^skip\b/i.test(t)) return skipActive();
  if (a?.kind === "confirm" && /^(confirm|yes|yep|ok|okay|correct)\b/i.test(t)) return confirmAll(a);
  if (a?.kind === "snips" && /^(done|none|no)\b/i.test(t)) { S.skipped.add(askKey(a)); return nextAsk(); }
  const here = S.section && !S.all && !fromHome;   // inside one section's own chat
  if (/\b(help|how)\b/i.test(t)) { openPanel(); return say(p("I've opened the job aid for this page. Close it whenever you're ready.")); }
  if (/\b(download|word)\b/i.test(t)) {
    if (/\b(whole|all|report)\b/i.test(t)) return checkDownload(new Event("click"), `/api/download/${S.week}/all`);
    if (!S.section) return say(p("Which section's Word file? Say the section, for example “equities”."));
    return checkDownload(new Event("click"), `/api/download/${S.week}/${S.section}`);
  }
  if (!here && /\b(all|everything|whole)\b/i.test(t)) return doAll();
  const hit = INTENTS.find(([re]) => re.test(t));
  if (here && ((hit && hit[1] !== S.section) || /\b(all|everything|whole)\b/i.test(t))) {
    return say(p(`This chat is for ${title(S.section)} only. To work on another section, pick it in the rail or start from the home screen.`),
      el("div", { class: "actions" }, el("button", { type: "button", class: "ghost", onclick: goHome }, "Back to all sections")));
  }
  if (hit) return /\b(draft|write|go)\b/i.test(t) && S.section === hit[1] ? draft() : start(hit[1], true);
  if (/\b(draft|go|start|yes|ready)\b/i.test(t) && S.section) {
    const owed = S.extras ? [] : pending().filter((x) => x.required);
    if (owed.length && S.active && !/\bdraft\b/i.test(t)) return say(p(`I still need ${owed.map((x) => x.label).join(", ")}. Answer the card above, say “skip the rest”, or say “draft it” to go ahead without.`));
    if (owed.length) say(p(`Drafting without ${owed.map((x) => x.label).join(", ")}. Those parts will be marked missing.`));
    return draft();
  }
  if (here) return say(p(`I didn't catch that. For ${title(S.section)} you can answer the card above, or say “skip”, “draft” or “download”.`));
  say(p("I draft one weekly section at a time. Tell me which one, or tap a suggestion:"),
    el("div", { class: "actions" }, S.plan.sections.map((s) => el("button", { type: "button", class: "ghost", onclick: () => start(s.slug, true) }, s.title)),
      el("button", { type: "button", class: "ghost", onclick: doAll }, "All of them")));
}

function act(what) {
  if (what === "new") sessionStorage.setItem("cwa-fresh", new Date().toISOString());
  if (what === "home" || what === "new") return goHome();
  if (what === "aid") return openPanel();
  if (what === "tour") return startTour();
  if (what === "reload") return location.reload();
  if (what === "recheck") return api("/api/hello").then((h) => { S.hello = h; showModel(); say(h.problem ? p("Still not set up: see the card at the start.") : p("All set now. Carry on.")); }).catch(fail);
  if (what === "prepare") return S.section && start(S.section, true);
  if (what.startsWith("upload:")) {
    const a = [...S.asks, ...S.optional].find((x) => x.key === what.slice(7)) || { key: what.slice(7), label: "the file", accept: ".pdf" };
    return pick(a);
  }
  if (what === "approve") return S.section && approveNow();
  if (what === "edited") return S.section && pickEdited();
  if (what === "edited-sure") return S.editedFile?.slug === S.section && S.editedFile.week === S.week && sendEdited(S.editedFile.file, true);
  if (what.startsWith("draft:")) return draft(what.slice(6));
  if (what.startsWith("watch:")) {
    const [, id, section, week] = what.split(":");
    stopPoll(); S.convo++;
    Object.assign(S, { section, week, active: null }); $("#week").value = week;
    thread().replaceChildren(); drawRail();
    return watch(id, section, true);
  }
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  $("#theme").textContent = theme === "dark" ? "Light mode" : "Dark mode";
  $("#theme").setAttribute("aria-pressed", String(theme === "dark"));
}

document.addEventListener("click", (e) => { const t = e.target.closest("[data-do]"); if (t) act(t.dataset.do); });
document.querySelectorAll("[data-composer]").forEach((f) => f.addEventListener("submit", (e) => {
  e.preventDefault(); const i = f.querySelector("input"); const v = i.value; i.value = ""; heard(v);
}));
// A one-line box drops the line breaks of a pasted list, so they are kept as semicolons.
document.querySelectorAll("[data-composer] input").forEach((i) => i.addEventListener("paste", (e) => {
  const text = e.clipboardData.getData("text").trim();
  if (!text.includes("\n") || S.active?.kind === "table") return;
  e.preventDefault();
  i.setRangeText(text.split(/\s*\n\s*/).filter(Boolean).join("; "), i.selectionStart, i.selectionEnd, "end");
}));
$("#attach").addEventListener("click", () => {
  if (S.active?.kind === "upload") return pick(S.active);
  say(p("Nothing to upload right now. I'll ask when I need a file."));
});
$("#week").addEventListener("change", async (e) => {
  S.week = e.target.value;
  const parts = [$("#rail-sections"), $("#rail-tools"), $("#home")];   // nothing opens from the old week's plan while the new one loads
  parts.forEach((n) => { n.inert = true; });
  try { await goHome(); } finally { parts.forEach((n) => { n.inert = false; }); }
});
$("#theme").addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  localStorage.setItem("cwa-theme", next); applyTheme(next);
});
