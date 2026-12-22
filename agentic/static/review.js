"use strict";

// Going through a draft in the chat: one flagged item at a time, then approve or reject.

function toast(text) {
  const box = $("#toasts");
  const t = el("div", { class: "toast" }, el("span", { class: "tick", "aria-hidden": "true" }, "✓"), el("span", {}, text));
  box.append(t);
  setTimeout(() => t.remove(), 4000);
}

const LEVEL = { fix: "Fix before approving", look: "Quick look", info: "For information" };
const reviewing = () => S.review && S.review.section === S.section && S.review.week === S.week && !S.review.data.decision;
const reviewUrl = () => `/api/review/${S.week}/${S.section}`;

async function reviewOpen() {
  const still = current();
  let data;
  try { data = await api(reviewUrl()); } catch (err) { if (still()) fail(err); return; }
  if (!still()) return;
  if (S.active?.chart) S.active = null;   // the review is the question now, not the chart that was waiting
  S.review = { section: S.section, week: S.week, data, passed: new Set(), warned: false, item: null };
  if (data.decision) {
    say(p(`This draft was already ${data.decision}${data.by ? ` by ${data.by}` : ""}. Say “redraft” for a new one, or “download”.`));
    return;
  }
  const [fix, look, info] = ["fix", "look", "info"].map((l) => data.flagged.filter((i) => i.level === l && !i.resolution).length);
  say(p(`${fix || look ? `${fix} to fix before approving and ${look} for a quick look need your answer. Here they are, one at a time.` : "Nothing here needs you before approving."}${info ? ` ${info} more ${info === 1 ? "is" : "are"} for information only: say “show the rest” to go through them too.` : ""} You can say “approve” or “reject” whenever you're ready.`), tracker(4),
    data.also.length ? el("details", { open: true }, el("summary", {}, `Also check these in the draft (${data.also.length})`),
      el("ul", {}, data.also.map((m) => el("li", {}, m.level === "fix" ? el("b", {}, "Fix before approving: ") : null, m.ref ? `${m.ref}: ` : "", m.why)))) : null);
  reviewNext();
}

function reviewNext() {
  const r = S.review;
  const list = r.unchecked ? [...r.data.flagged, ...r.data.unverified] : r.data.flagged.filter((i) => i.level !== "info");
  const rest = [...r.data.flagged.filter((i) => i.level === "info" && !i.resolution), ...r.data.unverified].length;
  const item = list.find((i) => !i.resolution && !r.passed.has(i.ref));
  r.item = item || null;
  // charts that weren't drawn all ask the same thing, so they are answered together
  r.group = item?.undrawn ? list.filter((i) => i.undrawn && !i.resolution && !r.passed.has(i.ref)) : item ? [item] : [];
  if (!item) {
    const fix = [...r.data.flagged, ...r.data.unverified].filter((i) => i.resolution === "fix_needed").length;
    say(p((fix ? `That's all of them, and you marked ${fix} as needing fixing. Send “reject” to record that and draft again, or “approve” if it can go as it is.`
      : "That's all of them. Shall I record this section as approved, or rejected?")
      + (!r.unchecked && rest ? ` Say “show the rest” to go through the other ${rest}: routine notes, and figures with only one source.` : "")));
    return suggest(fix ? "Reject" : "Approve");
  }
  const many = r.group.length > 1;
  const words = ["“keep”", "“needs fixing” and a note", item.can.includes("change") ? "“change to” and your wording" : null,
    item.can.includes("remove") ? "“remove”" : null, item.can.includes("drop") ? "“remove finding”" : null, "“skip”"].filter(Boolean);
  toolSay(el("div", { class: "card" },
    el("h3", {}, many ? `Flagged: ${r.group.length} charts I couldn't draw` : `${item.status === "flagged" ? LEVEL[item.level] : "Only one source"}: ${item.ref}`),
    many ? [el("ul", { class: "ticks" }, r.group.map((i) => el("li", {}, el("span", { class: "wait" }, "•"), el("span", {}, i.ref.replace(/: not drawn$/, ""), " ", el("small", {}, i.why[0]))))),
      p("Where you sent the team's image, the Word file uses it. The others show as “Chart to add”. Your answer covers all of them.")]
      : item.why.map((w) => el("p", { class: "why" }, w)),
    item.text && !many ? el("p", {}, item.text) : null,
    item.quote ? el("p", { class: "src" }, `Source says: “${item.quote}”`) : null,
    /^https?:\/\//.test(item.url) ? el("p", { class: "src" }, el("a", { href: item.url, target: "_blank", rel: "noopener noreferrer" }, "Open the source")) : null,
    el("p", { class: "src" }, `Say ${words.join(", ")}.`),
    el("div", { class: "actions" }, [["Keep", "keep"], ["Needs fixing", "needs fixing"], ["Skip", "skip"]].map(([label, text]) =>
      el("button", { type: "button", class: "ghost", onclick: () => r.item === item && reviewHeard(text) }, label)))));
  suggest(item.status === "flagged" ? "" : "keep");   // a flagged item is the analyst's own call, so nothing is filled in for them
}

// True when the words were about the review; anything else falls through to the usual chat.
function reviewHeard(t) {
  if (!reviewing()) return false;
  const r = S.review, item = r.item;
  const did = (f) => { me(t); f(); return true; };
  let m;
  if (/^ap+r?o+v/i.test(t)) return did(() => reviewDecide("approved"));
  if (/^rej/i.test(t)) return did(() => reviewDecide("rejected"));
  if (/^show (the )?(unchecked|rest)/i.test(t)) return did(() => { r.unchecked = true; reviewNext(); });
  if (/^(skip|next|later|pass)\b/i.test(t) && item) return did(() => { r.group.forEach((i) => r.passed.add(i.ref)); reviewNext(); });
  if (/^(keep|accept|ok|okay|fine|yes|yep|agreed?|good|correct|right|looks (good|fine|right)|its fine)\b/i.test(t) && item) return did(() => reviewSend("keep", ""));
  if ((m = /^(?:needs? (?:a )?fix(?:ing)?|fix(?: it| needed)?|wrong|incorrect|not right)\b[:,]?\s*(.*)$/is.exec(t)) && item) return did(() => reviewSend("fix", m[1]));
  if ((m = /^change (?:it )?to\b[:,]?\s*(.+)$/is.exec(t)) && item) return did(() => reviewSend("change", m[1]));
  if (/^remove finding\b/i.test(t) && item) return did(() => reviewSend("drop", ""));
  if (/^remove\b/i.test(t) && item) return did(() => reviewSend("remove", ""));
  if (item && !/\b(download|word|draft|redraft|help|how|all|everything|whole|review|https?)\b/i.test(t)) {
    return did(() => { say(p("I didn't catch that for this item. Say “keep”, “needs fixing” and a note, or “skip”. To finish, say “approve” or “reject”.")); suggest(""); });
  }
  return false;
}

async function reviewSend(action, text) {
  const still = current(), r = S.review;
  let data;
  try {
    for (const i of r.group) r.data = data = await api(`${reviewUrl()}/item`, { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ run_id: r.data.run_id, index: i.index, action, text }) });
  } catch (err) { if (still()) fail(err); return; }
  if (!still()) return;
  if (action === "change") r.passed.add(r.item.ref);   // the rewritten sentence may still be flagged; it was seen
  r.data = data;
  toast({ keep: "Kept", fix: "Marked as needing fixing", change: "Sentence changed", remove: "Sentence removed", drop: "Finding removed" }[action]);
  if (data.left_out) say(p(leftOut(data).trim()));
  reviewNext();
}

async function reviewDecide(decision) {
  const still = current(), r = S.review;
  const unseen = r.data.flagged.filter((i) => !i.resolution && i.level !== "info").length;
  const fix = [...r.data.flagged, ...r.data.unverified].filter((i) => i.resolution === "fix_needed").length;
  const stray = r.data.also.filter((m) => m.level === "fix");
  if (decision === "approved" && (unseen || fix || stray.length) && !r.warned) {
    r.warned = true;
    say(p([fix ? `You marked ${plural(fix, "item")} as needing fixing, and approving won't fix ${fix === 1 ? "it" : "them"}.` : "",
      unseen ? `You haven't answered ${plural(unseen, "item")}.` : "", ...stray.map((m) => `${m.ref}: ${m.why}.`), "Send “approve” again to approve the section as it is."].filter(Boolean).join(" ")));
    return suggest("Approve");
  }
  let data;
  try {
    data = await api(`${reviewUrl()}/decide`, { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ run_id: r.data.run_id, decision, flagged: r.data.flagged.length }) });
  } catch (err) { if (still()) fail(err); return; }
  if (!still()) return;
  r.data = data;
  toast(`${title(S.section)} ${decision}`);
  loadPlan();
  if (decision === "rejected") { say(p("Recorded as rejected. Say “redraft” when you want a new one.")); return suggest("Redraft"); }
  const href = `/api/download/${S.week}/${S.section}`;
  say(p("Approved. "), el("div", { class: "actions" },
    el("a", { class: "primary", href, download: "", style: "text-decoration:none", onclick: (e) => checkDownload(e, href) }, "Download Word file")),
    el("p", { class: "muted" }, "Say “download the whole report” for every section in one file."));
}

// ---------- a link the analyst wants read --------------------------------------------------------------------------------------

// Asked only where a link has somewhere to go.
async function offerLink() {
  const still = current();
  const got = await api(`/api/sources/${S.week}/${S.section}`).catch(() => null);
  if (!still() || !got) return;
  if (S.linkOffered === S.convo) return;   // once a chat is enough
  S.linkOffered = S.convo;
  if (got.pieces.length) return got.reads && say(p("Is there a page you want me to read first? Paste its link here."));
  if (S.section === "focus") say(p("I'll propose the section titles. To set your own, and to add links to them, send “topic” followed by your topic and then your titles as a list."));
}

async function addLink(url) {
  const still = current();
  let got;
  try { got = await api(`/api/sources/${S.week}/${S.section}`); } catch (err) { if (still()) fail(err); return; }
  if (!still()) return;
  if (!got.pieces.length) {
    return say(p(S.section === "focus" ? "Give me the section titles first, so the link has a part to go to: send “topic” followed by your topic and then your titles as a list."
      : "This section has no searched part that a link could go to."));
  }
  S.link = { url, section: S.section, pieces: got.pieces };
  if (got.pieces.length === 1) return sendLink(got.pieces[0].subject);
  say(p("Which part is that link for? Type its number."), el("ol", {}, got.pieces.map((x) => el("li", {}, x.subject))));
}

async function sendLink(subject) {
  const still = current(), url = S.link.url;
  S.link = null;
  let got;
  try {
    got = await api(`/api/sources/${S.week}/${S.section}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ url, subject }) });
  } catch (err) { if (still()) fail(err); return; }
  if (!still()) return;
  toast("Source saved");
  say(p(`Saved the page from ${got.host || "that link"} for “${got.subject}”.`
    + (got.reads ? " The draft will read it." : " Note: the local model doesn't read saved links, only the production (Bedrock) model does.")
    + " Paste another, or send “Draft it”."));
  suggest("Draft it");
}

async function saveTopic(text) {
  const still = current();
  try {
    take(await api(`/api/focus/${S.week}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text }) }));
  } catch (err) { if (still()) fail(err); return; }
  if (!still()) return;
  toast("Topic saved");
  nextAsk();
}

// The analysts' own calls that are typed, not worked out; they can be given from anywhere in the section's chat.
const NOTES = { fixed_income: [["bidding_range", /bidding range/i, "bidding range"], ["inflation_projection", /inflation projection/i, "inflation projection"]] };

function noteHeard(t) {
  const hit = (NOTES[S.section] || []).find(([, re]) => re.test(t));
  if (!hit) return false;
  me(t);
  const m = /^(?:the |our |my )?(?:recommended )?(?:t-?bond )?(?:bidding range|inflation projection)(?: is| are)?\s*[:\-–=]\s*(\S[\s\S]*)$/i.exec(t);
  if (m) saveNote(hit[0], hit[2], m[1].trim());
  else say(p(`Send it to me like this: “${hit[2]}: ” followed by your wording, for example “${hit[2]}: ${hit[0] === "bidding_range" ? "Our recommended bidding range for FXD1/2019/015 is 12.6%-12.8%" : "to remain within 7.2% to 7.5%"}”.`));
  return true;
}

async function saveNote(key, label, text) {
  const still = current();
  let saved;
  try {
    saved = await api(`/api/form/${S.week}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ notes: { [key]: text } }) });
  } catch (err) { if (still()) fail(err); return; }
  if (!still()) return;
  toast("Saved");
  if (saved.left_out) {
    say(p(leftOut(saved).trim()));
    text = text.slice(0, text.toLowerCase().lastIndexOf(saved.left_out.toLowerCase())).trim();
  }
  if (S.poll) return say(p(`Saved the ${label}: ${text}. The draft running now started without it, so say “redraft” when it finishes.`));
  if (saved.placed) {
    say(p(`I put the ${label} in the draft: ${text}. Nothing else in it changed, so there is no need to redraft.`));
    if (reviewing()) return reviewOpen();   // the open review is of the draft before this change
    return suggest("Review");
  }
  say(p(`Saved the ${label}: ${text}. Say “redraft” to put it in the draft.`));
  suggest("Redraft");
}
