"use strict";

// The pages that are not a weekly section. Each is its own chat, kept like a section's, and is asked about one thing at a time.
const TOOLS = [
  { slug: "mmf", title: "MMF ranking", note: "today's fund table", icon: "rank" },
  { slug: "tbill", title: "T-bills", note: "CBK check and emails", icon: "bill" },
  { slug: "tbond", title: "T-bonds", note: "CBK check and emails", icon: "bank" },
];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const todayIso = () => new Date().toLocaleDateString("en-CA");

function drawTools() {
  $("#rail-tools").replaceChildren(...TOOLS.map((t) => el("li", {},
    el("button", { type: "button", "aria-current": S.tool === t.slug ? "true" : false, onclick: () => openTool(t.slug) },
      railIcon(t.icon, "ready"), t.title, el("small", {}, t.note)))),
    el("li", {}, el("button", { type: "button", onclick: downloadsPage },
      railIcon("download", "ready"), "Downloads", el("small", {}, "past Word files"))));
}

function openTool(slug, quiet = false) {
  return slug === "mmf" ? mmfOpen(quiet) : noticeOpen(slug, quiet);
}

// The shared start of a tool's chat: its own thread, its own history, nothing carried over from a section.
function toolStart(slug, quiet) {
  stopPoll();
  Object.assign(S, { all: false, convo: S.convo + 1, section: null, tool: slug, active: null });
  $("#home").hidden = true; $("#chat").hidden = false;
  if (!quiet) { flush(); thread().replaceChildren(); }
  drawRail();
  $("#ask-chat").placeholder = `Reply to the ${title(slug)} assistant…`;
  beginSegment(slug);
}

// One card at a time; the newest is the one the tour points at.
function toolSay(...content) {
  document.querySelectorAll("[data-tour=ask]").forEach((n) => n.removeAttribute("data-tour"));
  const b = say(...content);
  b.closest(".msg").dataset.tour = "ask";
  return b;
}

// ---------- MMF ranking -----------------------------------------------------------------------------------------------------

async function mmfOpen(quiet = false) {
  toolStart("mmf", quiet);
  Object.assign(S, { mmf: null, day: todayIso() });
  const still = current();
  let v;
  try { v = await api(`/api/mmf/${S.day}`); } catch (err) { if (still()) fail(err); return; }
  if (!still()) return;
  if (v.ranking) {
    S.mmf = { ...v, next: { kind: "done" } };
    say(p(`The ranking for ${v.day_label} is already made. Download it below, or say “make the ranking again” to redo it.`));
    return mmfResult(v);
  }
  say(p(`MMF ranking${v.next.kind === "snip" ? "" : ` for ${v.day_label}`}. I read the paper's fund table, ask only about what I can't settle myself, and make the one-page ranking.`));
  mmfNext(v);
}

function mmfNext(v) {
  S.mmf = v;
  const a = v.next;
  if (a.kind === "snip") return mmfSnipCard();
  if (a.kind === "read") return mmfRead();
  if (["cell", "duplicate", "new_fund", "missing_rate"].includes(a.kind)) return mmfBoard(v);
  if (a.kind === "cell") {
    const read = [a.name || "no name", a.currency || "no currency", a.rate ? `${a.rate}%` : "no rate"].join(", ");
    return toolSay(p(`I couldn't read the ${a.missing} on row ${a.row}. I have: ${read}. What is the ${a.missing}? Type it, or say “ignore” to leave the row out.`));
  }
  if (a.kind === "duplicate") {
    return toolSay(p(`${a.fund} is on the page more than once: ${a.rows.map((r) => `row ${r.id} (${r.rate}%)`).join(" and ")}. Which row should I ignore? Type its number.`));
  }
  if (a.kind === "new_fund") {
    const read = `${a.currency === "USD" ? "a USD fund" : "a shilling fund"} read at ${a.rate}%`;
    toolSay(p(`“${a.name}” (${read}) isn't on your list yet. Say “add” to put it on the list, “leave out” to skip it for good, or “same as” and the name of the listed fund it is.`),
      ...(a.maybe ? [p(`It may be ${a.maybe}: send “same as ${a.maybe}” if so.`)] : []));
    return suggest(a.maybe ? `same as ${a.maybe}` : "leave out");
  }
  if (a.kind === "missing_rate") {
    if (a.left > 1) {
      toolSay(p(`${a.left} funds on your list aren't in today's paper: ${a.funds.join(", ")}. To rank without them, say “remove all”. Or give one fund's rate, like “${a.fund.split(" ")[0]} 10.47”, or say “remove ${a.fund.split(" ")[0]}”.`));
      return suggest("remove all");
    }
    return toolSay(p(`${a.fund} (${a.currency}) is on your list but I can't find it in today's paper. What is its rate? Type the percentage, or say “remove” to rank without it.`));
  }
  if (a.kind === "ready") {
    toolSay(p(`Everything is in: ${plural(v.kes, "shilling fund")} and ${plural(v.usd, "USD fund")}. Shall I make the ranking?`),
      el("div", { class: "actions" }, el("button", { type: "button", class: "ghost", onclick: mmfAddCard }, "Add a fund not on the snip")));
    return suggest("Make the ranking");
  }
  return mmfResult(v);
}

// Everything still open on one card, the way the old page showed it: type rates down the column, press a button for a decision.
function mmfBoard(v) {
  const still = current();
  const card = el("div", { class: "card board" });
  toolSay(p("Here is everything to settle before the ranking. Do it on this card in any order, or type an answer below as before."), card);
  const send = async (items) => {
    try {
      const got = await api(`/api/mmf/${S.day}/fix`, json("POST", { items }));
      if (!still()) return;
      S.mmf = got.view;
      if (got.view.todo.length) return draw(got.view.todo, got.errors);
      card.remove();
      mmfNext(got.view);
    } catch (err) { if (still()) fail(err); }
  };
  const draw = (todo, errors = {}) => {
    const typed = [];
    const rate = (item, label) => {
      const input = el("input", { type: "text", inputmode: "decimal", placeholder: "Rate %", size: "7", "aria-label": `${label}: rate` });
      input.addEventListener("keydown", (e) => { if (e.key === "Enter" && input.value.trim()) { e.preventDefault(); send([{ id: item.id, value: input.value.trim() }]); } });
      typed.push(() => input.value.trim() && { id: item.id, value: input.value.trim() });
      return input;
    };
    const btn = (text, item, value, cls = "ghost") => el("button", { type: "button", class: cls, onclick: () => send([{ id: item.id, value }]) }, text);
    const row = (item, label, ...controls) => el("div", { class: "board-row" }, el("span", { class: "board-name" }, label), ...controls,
      errors[item.id] ? el("small", { class: "board-err", role: "alert" }, errors[item.id]) : null);
    const rows = todo.map((i) => {
      if (i.kind === "cell") {
        const what = `Row ${i.row}: ${i.name || "no name"}`;
        const ctl = i.missing === "currency" ? [btn("USD", i, "USD"), btn("KES", i, "KES")] : [rate(i, what)];
        return row(i, `${what} (${i.missing} unreadable)`, ...ctl, btn("Ignore row", i, "ignore"));
      }
      if (i.kind === "duplicate") return row(i, `${i.fund} is on the page twice`, ...i.rows.map((r) => btn(`Ignore row ${r.id} (${r.rate}%)`, i, String(r.id))));
      if (i.kind === "new_fund") {
        return row(i, `${i.name} · ${i.currency === "USD" ? "USD" : "KES"} ${i.rate}% · not on your list`, btn("Add to list", i, "add"), btn("Leave out", i, "leave out"),
          ...(i.maybe ? [btn(`Same as ${i.maybe}`, i, `same as ${i.maybe}`)] : []));
      }
      return row(i, `${i.fund} · ${i.currency} · on your list, not in the paper`, rate(i, i.fund), btn("Remove from this ranking", i, "remove from this ranking"));
    });
    const missing = todo.filter((i) => i.kind === "missing_rate");
    card.replaceChildren(el("h3", {}, "To settle"),
      ...(missing.length ? [p("“Remove from this ranking” leaves a fund out of this day's ranking only. It stays on your list.")] : []), ...rows,
      el("div", { class: "actions" },
        el("button", { type: "button", class: "primary", onclick: () => { const items = typed.map((f) => f()).filter(Boolean); if (items.length) send(items); } }, "Save the rates I typed"),
        missing.length > 1 ? btn(`Remove all ${missing.length} from this ranking`, missing[0], "remove all") : null,
        el("button", { type: "button", class: "ghost", onclick: mmfAddCard }, "Add a fund not on the snip"),
        el("button", { type: "button", class: "ghost", onclick: mmfSnipCard }, "Use another day's paper")));
  };
  draw(v.todo);
}

// A one-off for this day: the funds are the same every day, so the list is not touched.
function mmfAddCard() {
  const still = current();
  const name = el("input", { type: "text", maxlength: "80", placeholder: "Fund name", "aria-label": "Fund name", required: "" });
  const cur = el("select", { "aria-label": "Currency" }, ["KES", "USD"].map((c) => el("option", { value: c }, c)));
  const rate = el("input", { type: "text", inputmode: "decimal", size: "7", placeholder: "Rate %", "aria-label": "Rate", required: "" });
  const form = el("form", { class: "board-row" }, name, cur, rate, el("button", { type: "submit", class: "primary" }, "Add fund"));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const v = await api(`/api/mmf/${S.day}/add`, json("POST", { fund: name.value, currency: cur.value, rate: rate.value }));
      if (!still()) return;
      form.closest(".card").remove();
      say(p(`Added ${name.value.trim()} (${cur.value}, ${rate.value.trim().replace(/%$/, "")}%) for ${v.day_label} only.`));
      mmfNext(v);
    } catch (err) { if (still()) fail(err); }
  });
  toolSay(el("div", { class: "card" }, el("h3", {}, "Add a fund not on the snip"), p("For this day's ranking only. Your fund list stays as it is."), form));
  name.focus();
}

function mmfSnipCard() {
  // left empty, the date printed on the snip decides the day; it is never quietly taken as today's
  const when = el("input", { type: "date", max: todayIso() });
  const source = el("input", { type: "text", value: "Daily Nation", "aria-label": "The newspaper's name", maxlength: "80" });
  const a = { kind: "upload", key: "mmf", label: "The paper's fund table snip", accept: ".png,.jpg,.jpeg", limit: "up to 10 MB",
    send: async (files) => {
      const f = files[0], still = current(), chosen = when.value && when.value <= todayIso() ? when.value : "";
      if (!/\.(png|jpe?g)$/i.test(f.name)) return problem({ title: `${f.name} isn't an image I can read`, tone: "warn", why: "The fund table must come as a PNG or JPEG snip.",
        fix: ["Take a snip of the table and save it as PNG or JPEG.", "Send it again."] });
      me(f.name);
      const file = (day) => mmfFile(f, source.value.trim(), day);
      const wait = working("Looking for the date"), b = toolSay(p("Looking for the paper's date on the snip."), wait.line);
      let got;
      try { got = await api("/api/mmf-date", { method: "POST", body: f, quiet: true }); } catch (err) { if (still()) fail(err); return; } finally { wait.stop(); }
      if (!still()) return;
      if (got.day && chosen && got.day !== chosen) {
        return mmfChoose(`The paper is dated ${got.label}, but you chose ${dayWords(chosen)}. Which day should I file it under?`,
          [got.label, () => file(got.day)], [dayWords(chosen), () => file(chosen)]);
      }
      if (!got.day && !chosen) return mmfAskDay(file);
      b.append(p(got.day ? `The paper is dated ${got.label}, so I'm filing it under that day.` : `I can't see a date on the snip, so I'm using the day you chose, ${dayWords(chosen)}.`));
      return file(got.day || chosen);
    } };
  S.active = a;
  toolSay(el("div", { class: "card" }, el("h3", {}, a.label),
    p("Send me the page of the paper with the money market fund table: drop it here, or press + below. A PNG or JPEG is fine. Keep the date at the top of the page in the snip and I'll file it under that day."),
    uploadZone(a), el("label", { class: "fine" }, "Which day's paper is it? (only if the snip shows no date) ", when), " ",
    el("label", { class: "fine" }, "Which newspaper? ", source)));
}

const dayWords = (iso) => {
  const d = new Date(`${iso}T12:00:00`), part = (o) => d.toLocaleDateString("en-GB", o);
  return `${part({ weekday: "long" })} ${d.getDate()} ${part({ month: "long" })} ${d.getFullYear()}`;
};

// A question with a button for each answer; the buttons go once one is pressed.
function mmfChoose(question, ...choices) {
  const row = el("div", { class: "actions" }, ...choices.map(([text, then], i) =>
    el("button", { type: "button", class: i ? "ghost" : "primary", onclick: () => { row.remove(); me(text); then(); } }, text)));
  return toolSay(p(question), row);
}

function mmfAskDay(file) {
  const when = el("input", { type: "date", max: todayIso(), required: "", "aria-label": "The paper's date" });
  const form = el("form", { class: "board-row" }, when, el("button", { type: "submit", class: "primary" }, "Use this day"));
  form.addEventListener("submit", (e) => { e.preventDefault(); const day = when.value; form.remove(); me(dayWords(day)); file(day); });
  toolSay(p("I can't see a date on the snip. Which day's paper is it?"), form);
  when.focus();
}

// A day holds one snip, and a new one takes its rates and ranking with it: so a day already read is asked about first.
async function mmfFile(f, source, day) {
  const still = current();
  const put = async () => {
    S.day = day;
    try {
      const v = await api(`/api/mmf/${day}/snip?source=${encodeURIComponent(source)}`, { method: "PUT", body: f });
      if (still()) mmfNext(v);
    } catch (err) { if (still()) fail(err); }
  };
  let old;
  try { old = await api(`/api/mmf/${day}`); } catch (err) { if (still()) fail(err); return; }
  if (!still()) return;
  if (!old.read) return put();
  const keep = () => {
    S.day = day;
    if (!old.ranking) return mmfNext(old);
    S.mmf = { ...old, next: { kind: "done" } };
    mmfResult(old);
  };
  mmfChoose(`I already have a snip for ${old.day_label}${old.ranking ? ", and its ranking is made" : ""}. Replacing it clears that day's rates and answers${old.ranking ? ", and its ranking" : ""}.`,
    ["Keep the one I have", keep], ["Replace it", put]);
}

async function mmfRead() {
  const still = current(), wait = working("Reading", { timer: true });
  const b = toolSay(p(`Reading the table from the snip for ${S.mmf.day_label}. This takes about a minute.`), wait.line);
  try { await api(`/api/mmf/${S.day}/read`, { method: "POST", quiet: true }); } catch (err) { wait.stop(); if (still()) fail(err); return; }
  while (still()) {
    await sleep(2000);
    let v;
    try { v = await api(`/api/mmf/${S.day}`, { quiet: true }); } catch (err) { wait.stop(); if (still()) fail(err); return; }
    if (!still()) return;
    if (v.reading?.state === "failed") { wait.stop(); problem(v.reading.error); S.mmf = v; return mmfSnipCard(); }
    if (v.reading?.state === "done" || v.read) { wait.stop(); b.append(p("Read.")); return mmfNext(v); }
  }
}

async function mmfEdit(query, value) {
  const still = current();
  S.editing = null;
  let got;
  try { got = await api(`/api/mmf/${S.day}/edit`, json("POST", { query, value: value || "" })); } catch (err) { if (still()) { S.editing = query; fail(err); } return; }
  if (!still()) return;
  if (!got.funds.length) return toolSay(p(`I don't have a fund called “${query}” today. Type part of its name, like “edit absa”.`));
  if (got.funds.length > 1) {
    return toolSay(p(`That matches ${got.funds.map((f) => `${f.fund} (${f.currency}, ${f.rate ? `${f.rate}%` : "no rate"})`).join(" and ")}. Say which, like “edit ${query} usd” or more of the name.`));
  }
  const f = got.funds[0];
  if (!got.view) {
    S.editing = query;
    return toolSay(p(`${f.fund} (${f.currency}) is ${f.rate ? `${f.rate}%` : "removed from this ranking"}. What should it be? Type the percentage.`));
  }
  S.mmf = got.view;
  say(p(`Changed ${f.fund} (${f.currency}) to ${f.rate}%.`));
  if (got.view.next.kind !== "done") return mmfNext(got.view);   // still questions open: carry on with them
  toolSay(p("The PDF already made still has the old figure. Make the ranking again to update it."));
  suggest("Make the ranking again");
}

async function mmfGenerate() {
  const still = current();
  try {
    const v = await api(`/api/mmf/${S.day}/generate`, { method: "POST" });
    if (still()) mmfNext(v);
  } catch (err) { if (still()) fail(err); }
}

function mmfResult(v) {
  const r = v.ranking || {};
  const href = `/api/mmf/${v.day}/pdf`;
  const wait = working("Drawing the preview");
  document.querySelectorAll("[data-tour=result]").forEach((n) => n.removeAttribute("data-tour"));
  say(el("div", { class: "card", "data-tour": "result" }, el("h3", {}, `The ranking for ${v.day_label} is made`),
    el("div", { class: "stats" }, el("div", { class: "stat" }, el("b", {}, r.shilling ?? v.kes), "shilling funds"),
      el("div", { class: "stat" }, el("b", {}, r.usd ?? v.usd), "USD funds"),
      el("div", { class: "stat" }, el("b", {}, r.cytonn || "–"), "Cytonn's yield")),
    r.source ? p(`From ${r.source}.`) : null,
    wait.line, el("img", { class: "preview", onload: wait.stop, onerror: wait.stop, src: `/api/mmf/${v.day}/preview.png?at=${encodeURIComponent(r.generated_at || "")}`, alt: `Preview of the ranking for ${v.day_label}` }),
    el("div", { class: "actions" }, el("a", { class: "primary", "data-tour": "download", href, download: "", style: "text-decoration:none",
      onclick: (e) => checkDownload(e, href) }, "Download the PDF"),
      el("button", { type: "button", class: "ghost", onclick: mmfSnipCard }, "Use another day's paper"))));
  suggest("Make the ranking again");
}

async function mmfHeard(t) {
  me(t);
  const v = S.mmf, a = v?.next, still = current();
  if (/^(help|how)\b/i.test(t)) { openPanel(); return say(p("I've opened the job aid for this page.")); }
  if (!a) return say(p("One moment, I'm still getting today's page ready."));
  // a value already given can be changed at any point: “edit absa”, or “change absa usd to 5.2”
  const change = /^(?:i (?:want|need) to |can i |please )?(?:edit|change|correct|update)\s+(.+?)(?:\s+to\s+([\d.]+)\s*%?)?$/i.exec(t);
  if (change) return mmfEdit(change[1], change[2]);
  if (S.editing && /^[\d.]+\s*%?$/.test(t)) return mmfEdit(S.editing, t);
  S.editing = null;
  if (INTENTS.some(([re]) => re.test(t)) || /\b(everything|do them all|draft all)\b/i.test(t)) {
    return say(p("This chat is for the MMF ranking only. To draft a section, pick it in the rail or start from the home screen."));
  }
  if (a.kind === "ready" || a.kind === "done") {
    if (/\b(download|pdf)\b/i.test(t) && v.ranking) return checkDownload(new Event("click"), `/api/mmf/${v.day}/pdf`);
    if (/\b(make|rank|yes|go|again|redo|ready)\b/i.test(t)) return mmfGenerate();
    return say(p(a.kind === "done" ? "Today's ranking is made. Say “make the ranking again” to redo it, or “download”." : "Say “make the ranking” when you're ready."));
  }
  if (a.kind === "snip") return say(p("Send me the snip first: drop it on the card above, or press + below."));
  if (a.kind === "read") return /\b(again|retry|read)\b/i.test(t) ? mmfRead() : say(p("I'm reading the snip. Say “try again” if it seems stuck."));
  try {
    const next = await api(`/api/mmf/${S.day}/answer`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ kind: a.kind, value: t }) });
    if (still()) mmfNext(next);
  } catch (err) { if (still()) { fail(err); mmfNext(S.mmf); } }
}

// ---------- T-bills and T-bonds ---------------------------------------------------------------------------------------------

const stamp = (iso) => new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });

function noticeFile(kind, date) {
  const href = `/api/notice/${kind}/${date}.docx`;
  return el("a", { href, download: "", onclick: (e) => checkDownload(e, href) }, "Word file");
}

function noticeCard(kind, page) {
  const c = page.check;
  const rows = page.history.map((h) => el("li", {}, el("span", { class: h.emailed_at ? "" : "wait", "aria-hidden": "true" }, h.emailed_at ? "✓" : "•"),
    el("span", {}, el("b", {}, `Value date ${h.value_date}`), el("br"),
      el("small", {}, h.emailed_at ? `Emailed ${stamp(h.emailed_at)} to ${h.emailed_to.join(", ")}` : "Drafted, not emailed"), " ", noticeFile(kind, h.value_date))));
  return el("div", { class: "card", "data-tour": "notice" }, el("h3", {}, page.title),
    p(c ? `CBK last checked ${stamp(c.at)}. ${c.detail}` : "CBK has not been checked yet."),
    el("p", { class: "src" }, page.watching ? "Automatic checks and emails are on here." : "Automatic checks and emails are off here. I check when you ask."),
    el("h3", {}, "History"), rows.length ? el("ul", { class: "ticks" }, rows) : p("No notices yet."));
}

async function noticeShow(kind, lead) {
  const still = current();
  let page;
  try { page = await api(`/api/notice/${kind}`); } catch (err) { if (still()) fail(err); return; }
  if (!still()) return;
  if (lead) say(p(lead));
  toolSay(noticeCard(kind, page));
  suggest("Check CBK now");
}

function noticeOpen(kind, quiet = false) {
  toolStart(kind, quiet);
  return noticeShow(kind, `I look up CBK's ${title(kind) === "T-bills" ? "T-bill" : "T-bond"} results, draft the Word notice, and keep the history of what was emailed.`);
}

async function noticeCheck(kind, day) {
  const still = current(), wait = working("Looking at CBK", { timer: true });
  const steps = el("ul", { class: "ticks" });
  const b = toolSay(p("Checking CBK. This can take a minute or two."), steps, wait.line);
  let id;
  try { id = (await api(`/api/notice/${kind}/check${day ? `?day=${day}` : ""}`, { method: "POST", quiet: true })).id; } catch (err) { wait.stop(); if (still()) fail(err); return; }
  while (still()) {
    await sleep(1500);
    let job;
    try { job = await api(`/api/notice-job/${id}`, { quiet: true }); } catch (err) { wait.stop(); if (still()) fail(err); return; }
    if (!still()) return;
    steps.replaceChildren(...job.steps.map((s) => el("li", {}, el("span", { class: s.status === "done" ? "" : "wait", "aria-hidden": "true" }, s.status === "done" ? "✓" : s.status === "failed" ? "!" : "…"),
      el("span", {}, s.label, s.detail ? el("small", {}, ` ${s.detail}`) : null))));
    if (job.status === "running") continue;
    wait.stop();
    if (job.status === "failed") return problem(job.error);
    job.warnings.forEach((w) => b.append(p(w)));
    return noticeShow(kind, job.found.length ? `Drafted the notice for ${job.found.join(", ")}. It has not been emailed; the Word file is in the history below.` : "Nothing to draft yet.");
  }
}

function noticeHeard(t) {
  me(t);
  const kind = S.tool;
  if (/^(help|how)\b/i.test(t)) { openPanel(); return say(p("I've opened the job aid for this page.")); }
  const day = t.match(/\d{4}-\d{2}-\d{2}/)?.[0];
  if (day || /\b(check|look|cbk|again|yes|go|draft)\b/i.test(t)) return noticeCheck(kind, day);
  if (/\b(history|status|email|sent|last)\b/i.test(t)) return noticeShow(kind);
  return say(p(`This chat is for ${title(kind)} only. Say “check CBK now”, “check 2026-12-10” for another day, or “history”.`));
}
