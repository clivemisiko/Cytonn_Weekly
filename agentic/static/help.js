"use strict";

// The job aids, built like the main tool's (frontend/src/lib/help.ts and helptext.ts): a right-hand panel with the page's
// purpose, what you can do and what is worth knowing, and a spotlight tour. A tour step whose anchor is not on screen is
// skipped, so one tour serves every state of a page. Both are started by the buttons in the top bar; the panel also opens
// once, on a first visit.

const AIDS = {
  picker: {
    label: "Choosing a section",
    purpose: "The start of the week's work: choose the week, then the section to draft. I fetch what I can, ask only for the rest, draft, check every figure and hand you a Word file.",
    does: [
      { what: "Choose the week", how: "Weeks are named by the Friday they end on, and the chat starts on this week's. Each section shows who it is assigned to this week. Changing the week re-reads what each section still needs." },
      { what: "Open a section", how: "Press a card, or tell me in the message box, for example “draft equities”. The card marked Quickest start needs the least from you." },
      { what: "Draft everything", how: "“Draft them all, quickest first” goes section by section and stops only when it needs something from you." },
      { what: "Get an earlier file", how: "Downloads, in the side panel, lists every Word file taken and every day's MMF ranking, with its date, section and week." },
      { what: "See what a section needs", how: "Browse by section lists what I fetch myself and what I will ask you for, before you start." },
    ],
    watch: [
      "I never approve anything. You read the draft and the Word file, and you decide what goes out.",
      "With the local model, every draft is marked DEV MODE and NOT FOR CIRCULATION. Tables and checks are quick; each written piece can take several minutes.",
      "Up to three sections draft at once. If every seat is busy, yours waits in a queue, says how many are ahead, and starts by itself. You can keep giving another section its inputs meanwhile.",
      "Real Estate needs Bedrock: on the local model I keep your snips but can't draft the section. A sector with no snip is left out.",
      "A problem shows as a card that says what happened, why, and what to do, with a button to try again.",
      "If the page says the assistant is unavailable, check your internet, wait a minute and reload. If it still doesn't load, let Clive know. Nothing is lost: what you gave me before is already saved.",
    ],
    tour: [
      { anchor: "#week", title: "The week you are drafting", body: "The Friday the week ends on. Everything below, and every section in the rail, is for this week.", side: "right" },
      { anchor: "#rail-sections", title: "Where each section stands", body: "Green means ready now, amber means I need something from you, blue means it is already drafted. Press one to open it.", side: "right" },
      { anchor: "#home [data-composer]", title: "Or just tell me", body: "Type a section's name, or “do them all”. “skip”, “draft” and “download” work once you are inside a section.", side: "bottom" },
      { anchor: "#starters", title: "Suggested for you", body: "The five sections, quickest first, and a card to draft them all. Each says what it still needs from you.", side: "bottom" },
      { anchor: "#chips", title: "Browse by section", body: "Pick a section to see what I fetch myself and what I will ask you for.", side: "top" },
      { anchor: "#model-pill", title: "The model in use", body: "Which model writes the drafts. It is set in the .env file, not here.", side: "right" },
    ],
  },

  section: {
    label: "Working a section",
    purpose: "One section from start to finish: I fetch what I can, you give me what only you have, I draft and check every figure, and you download the Word file.",
    does: [
      { what: "Watch the fetch", how: "A green tick means I got it. A problem shows as a card with what to do next." },
      { what: "Know when I'm busy", how: "A turning circle means I'm working, with words saying what on. A step inside our chat shows in my message. Loading in the background shows as a banner at the top of the screen that fades away when it is done. Only the long jobs, like drafting, also show a timer." },
      { what: "Give me what I ask for", how: "One card at a time. Drop or choose a file, press the + beside the message box, type a value, paste a table, or confirm what I carried from last week." },
      { what: "Skip and come back", how: "Say “skip” or press Skip for now, and “skip the rest” (or Skip the rest) to leave everything still waiting. A skipped part is marked missing in the draft, and you can go back to it before drafting." },
      { what: "Draft it", how: "Send “Draft it” once I have finished reading and asking; before that I tell you what is still missing. Each real step shows as it happens, with a timer. You can leave the page open and come back." },
      { what: "Add charts", how: "After a draft I ask for each chart I couldn't draw, then offer the review. Send the team's image, skip it, or press Skip all the charts. Say “add charts” to be asked again later. A skipped one shows as “Chart to add” in the Word file." },
      { what: "Send a file that was late", how: "Open the section. If it was drafted without a file, a card says which one: press Send it now, send the final workbook, then “Draft it”." },
      { what: "Read the result and download", how: "The result card sorts everything into “Fix before approving”, “Quick look” and “For information” (nothing to do), then gives you the Word file. Downloading never approves a section: the list on the left says “downloaded, not approved” until it is settled." },
      { what: "Use the draft as it is", how: "Press Approve as is on the result card. If something still needs you I say so and ask once more." },
      { what: "Edit it in Word", how: "Email your edited Word file to the team as you already do. I read it from the team's inbox, so there is nothing extra to send. The section then shows whose file it is, when it came and what it changed in my draft, and Download gives that file. Press Approve this version when it is final. If it was not emailed, press Not emailed? Upload my version; uploading it approves the section." },
    ],
    watch: [
      "When several versions are emailed, the newest one sent counts and the earlier ones are kept. I leave out a copy of my draft with nothing changed, a file for two or more sections, Word files that are not an edited draft of mine, and files from senders who are not on the allowed list. A redraft starts over: send the edited version again.",
      "If a draft was downloaded or emailed and four hours later it is neither approved nor sent back edited, one reminder email goes out. It is never repeated for that section and week.",
      "The whole report in one file is made from my own drafts. If an edited version of a section came in, I name it, so you can use that file in its place.",
      "Flagged means the draft does not equal its own source after rounding. Check the figure against the source, not the wording.",
      "Not auto-verified is not a failure. It is a figure nobody could check mechanically, usually one you typed.",
      "A value you type is kept exactly as typed. A value I carried from last week is not used until you confirm it.",
      "Nothing in a draft is recalled from memory. Every figure traces to a document I fetched or you gave me.",
      "Every section keeps its conversations. Scroll up in a section to read earlier weeks' drafting, read only. Leave a section and come back the same day and its chat carries on; earlier days, and anything before you press New chat, are greyed above a line. A chat started from New chat is filed under the section it ends up on.",
      "A section's chat is only about that section. To work on another, pick it in the rail or press All sections above the chat (the chat is kept); only “Draft them all” walks through every section.",
      "Redraft writes a new draft from the inputs held now, and names the files it is using. The download always gives the newest one.",
      "Digital Payments needs nothing from you, so when automatic work is on it drafts itself on Saturday and the Word file is emailed to whoever is assigned it, approved or not. Draft it yourself first and yours is kept instead. No other section is drafted automatically: they wait for your inputs. If a file or figure comes in after any draft, I show “New files or figures came in after this draft” with a Redraft button.",
      "A draft made on the local model is marked DEV MODE in the app and in the Word file, and is never for circulation.",
      "The Word file links the words a fact came from, as the published issues do. It has no [1] markers, Sources list or dashes, and drafted figures read 1.2 mn, USD 200.0, Kshs 2.5 bn, 2.0%.",
    ],
    tour: [
      { anchor: ".thread .steps", title: "Where you are", body: "Fetch, your inputs, draft, check, Word file. The highlighted step is the one in progress.", side: "bottom" },
      { anchor: "[data-tour=ask]", title: "What I am asking for", body: "One card at a time. Fill it in, or skip it and come back. Everything you give me is saved straight away.", side: "top" },
      { anchor: "#attach", title: "Attach a file", body: "The + sends a file to whatever I am asking for. You can also drop a file on the card.", side: "top" },
      { anchor: "#ask-chat", title: "Type instead", body: "Type a value for the field I am asking about, or a command: skip, draft, download, help.", side: "top" },
      { anchor: ".thread .pulse", title: "While it drafts", body: "The time so far and the last step I reported. If this keeps counting, I am working, not stuck.", side: "top" },
      { anchor: "[data-tour=result]", title: "The result", body: "How many figures matched their sources, what to fix before approving, and what deserves a quick look. The rest is for information.", side: "top" },
      { anchor: "[data-tour=version]", title: "The edited version", body: "Whose file it is, when it came in, and every line it changed in my draft.", side: "top" },
      { anchor: "[data-tour=download]", title: "Download", body: "The Word file for this section. Downloading is not approving: approve it as it is, or edit it and email it to the team.", side: "top" },
      { anchor: "#rail-sections", title: "Move between sections", body: "The rail shows every section's state. Switching keeps what you have already given me.", side: "right" },
    ],
  },
};

AIDS.mmf = {
  label: "MMF ranking",
  purpose: "Today's money market fund ranking, one page. Send me the newspaper's fund table, and I read it, ask about only what I can't settle, and make the PDF.",
  does: [
    { what: "Use an earlier paper", how: "Send its snip with the date at the top of the page showing. I read the date and file the ranking under that day. If I can't see a date, I ask which day it is. If that day already has a snip, I ask before replacing it." },
    { what: "Change a rate", how: "Say “edit” and part of the fund's name, or “change absa usd to 5.2”, then make the ranking again." },
    { what: "Send today's snip", how: "Drop the PNG or JPEG of the page on the card, with the paper's date showing, or press + beside the message box. Tell me which newspaper it is." },
    { what: "Settle everything on one card", how: "After I read the table, one card lists everything still open: type rates down the column, press Add, Leave out or Remove from this ranking, or Save the rates I typed to send several at once. Add a fund not on the snip adds one by hand for that day only. You can still type an answer in your own words. I ask about a cell I couldn't read, a fund that appears twice, a fund that isn't on your list, and a listed fund missing from today's paper. Answer in your own words: “it is 10.47”, “Ndovu 10.47”, “please leave it out”, “same as” and the fund, “row 3”, “it is USD”. When several listed funds are missing from the paper I ask once: say “remove all” to rank without them. For a fund I don't know I suggest the listed fund it probably is: press Enter to accept." },
    { what: "Get a ranking already made today", how: "Open MMF ranking again: if today's ranking exists, I show it first, with the PDF to download. Say “make the ranking again” only if you want to redo it." },
    { what: "Make the ranking", how: "When nothing is open, say “make the ranking” (the words are already in the message box). Then download the PDF." },
  ],
  watch: [
    "A turning circle means I'm working: looking for the paper's date, saving an answer or making the PDF. Reading the table takes about a minute, so that one also shows a timer.",
    "A fund you add, leave out or match to another is remembered for every later day. Say “same as” and the listed fund's name to match one.",
    "“Remove from this ranking” leaves a fund out of that day's ranking only. It stays on your list, and I ask again the next day the paper lacks it. To put it back, say “edit” and its name, then type its rate.",
    "I never guess a figure. A cell I couldn't read twice the same way is left for you to type.",
    "This uses the same fund list and the same earlier rankings as the old MMF page, so nothing was lost by moving here.",
  ],
  tour: [
    { anchor: "#rail-tools", title: "Tools", body: "The MMF ranking lives here, under the sections. Each tool keeps its own conversations, so you can scroll up to earlier days.", side: "right" },
    { anchor: "[data-tour=ask]", title: "What I'm asking", body: "One question at a time. Answer in the message box below.", side: "top" },
    { anchor: "#attach", title: "Attach the snip", body: "The + sends an image when I'm waiting for the snip. You can also drop it on the card.", side: "top" },
    { anchor: "#ask-chat", title: "Type your answer", body: "A percentage, a name, or a short answer like “leave out”. Some of them are already filled in for you to send.", side: "top" },
    { anchor: "[data-tour=result]", title: "The result", body: "How many funds were ranked, and where Cytonn came.", side: "top" },
    { anchor: "[data-tour=download]", title: "Download", body: "The one-page PDF for the day.", side: "top" },
  ],
};

for (const [kind, name] of [["tbill", "T-bills"], ["tbond", "T-bonds"]]) {
  AIDS[kind] = {
    label: name,
    purpose: `CBK's ${name} results: when it was last checked, a Word notice on request, and the history of emails.`,
    does: [
      { what: "Check CBK", how: "Send “check CBK now” (already in the message box). For another day, say “check 2026-12-10”." },
      { what: "Get the notice", how: "Each drafted notice is in the history with its Word file." },
      { what: "See what was emailed", how: "The history shows the date and time, and who it went to. Say “history” to see it again." },
    ],
    watch: [
      "A check can take a minute or two. The turning circle and timer show it is still going.",
      "Checking by hand drafts the notice and never emails anyone.",
      "Automatic checks and emails are off in this assistant until the old page's watch is switched off, so the team is not emailed twice.",
      "This is the same history as the old page, so nothing was lost by moving here.",
    ],
    tour: [
      { anchor: "#rail-tools", title: "Tools", body: `${name} lives here, with its own conversations.`, side: "right" },
      { anchor: "[data-tour=notice]", title: "Status and history", body: "When CBK was last checked, and every notice drafted or emailed.", side: "top" },
      { anchor: "#ask-chat", title: "Ask for a check", body: "Send the words already here.", side: "top" },
    ],
  };
}

AIDS.section.does.push(
  { what: "Working on someone else's section", how: "You can read it and download it freely. Before your first change to it I ask “This is their section. Carry on anyway?”. The approval records your name." },
  { what: "Review it with me", how: "Send “review”. I show what to fix before approving first, then what needs a quick look; say “show the rest” for routine notes and figures with one source. For each, press Keep, Needs fixing or Skip, or type “needs fixing” and a note, “change to” and your wording, or “remove”. Charts I couldn't draw are one item, answered together. Then “approve” or “reject”. If you marked anything as needing fixing, I ask once more before approving." },
  { what: "Give the analysts' own calls (Fixed Income)", how: "Send “bidding range: ” or “inflation projection: ” followed by your wording, from anywhere in the chat. If the section is drafted and not yet approved or rejected, I put it straight into the draft without redrafting; otherwise the next draft uses it. The bidding range is the yields your team recommends for each bond on sale this week, for example “Our recommended bidding range for FXD1/2019/015 is 12.6%-12.8%”. It is printed as typed, and I send back anything without a percentage. I ask for the range before drafting, naming the bonds on sale; when I can see none is on sale it moves to the optional extras, where the inflation projection is. Pump prices are read from EPRA, and I only offer those boxes if that fails." },
  { what: "Come back to a section", how: "A section you already started carries on where you left it: I check the mailbox and the sources again and ask only for what is still missing. Nothing you gave me is asked twice. If it is already drafted, I show where it stands: waiting for your review, or approved and by whom." },
  { what: "Add a source", how: "Before drafting, paste a link into the message box and say which part it is for (in Real Estate, which sector: it works like a snip). The production model reads it; the local model does not." });
AIDS.section.watch.push("A file downloaded before approval says it is a draft for review.",
  "Focus of the Week: I keep the team's structure and collect research notes. I don't write the Focus text; you do.");

const THEME_STEP = { anchor: ".screen-theme", title: "Light or dark", body: "Switches the colours. The choice is remembered on this computer.", side: "bottom" };
Object.assign(AIDS, {
  signin: {
    label: "Signing in",
    purpose: "Your account for Cytonn Weekly. An admin adds you, and you get an email with a link to set your password.",
    does: [
      { what: "Sign in", how: "Type your email and password, then press Sign in. Press the eye in the password box to see what you typed, and again to hide it." },
      { what: "Stay signed in", how: "“Keep me signed in” is ticked by default: you stay signed in for two weeks, even after closing the browser. Untick it on a shared computer and you are signed out after 12 hours or when the browser closes." },
      { what: "Sign out", how: "Open your name at the foot of the rail and press Sign out, or Sign out everywhere to end every browser and computer you are signed in on. A new password also signs you out everywhere." },
      { what: "Forgotten password", how: "Press “Forgot your password?” and I email you a link to set a new one." },
      { what: "Too many attempts", how: "After five wrong passwords I ask you to wait before trying again, 30 seconds at first and never more than 15 minutes, and the message says how long. Trying during the wait does not make it longer. If you have forgotten the password, use “Forgot your password?” instead of guessing." },
      { what: "Set a password", how: "The link in your invitation or reset email opens this page. Use at least 8 characters." },
    ],
    watch: ["Adding, resetting and signing in work only for accounts on this server.", "If no email arrives, ask an admin to check your address under Team.", "If you are told your sign-in ended, it was ended from another place or has run out. Sign in again."],
    tour: [{ anchor: ".auth-form", title: "Your account", body: "Fill this in and press the green button.", side: "left" }, THEME_STEP],
  },
  assignments: {
    label: "Who drafts what",
    purpose: "Choose the analyst for each section of the coming Friday's report.",
    does: [
      { what: "Assign a section", how: "Pick a name on the section's card. It saves at once and emails that analyst a link to the draft page." },
      { what: "Take a name off", how: "Choose “Nobody yet”. No email is sent." },
    ],
    watch: ["Only people with the analyst role are listed. An admin adds them under Team.", "Choosing a name sends a real email when email is set up."],
    tour: [
      { anchor: ".desk-grid", title: "One card a section", body: "The green line turns into a name once someone is chosen.", side: "top" },
      { anchor: ".desk-nav", title: "Other pages", body: "Move between assignments, the team and downloads.", side: "bottom" },
      THEME_STEP,
    ],
  },
  activity: {
    label: "Activity",
    purpose: "Who did what, and when. Only admins see it.",
    does: [
      { what: "Find something", how: "Pick a section, week or person at the top." },
      { what: "See one section's story", how: "Press its name in the list: everything done to it that week, with the old and new wording, and what was flagged." },
      { what: "Keep a copy", how: "Press Export to a spreadsheet. It holds what the filters show." },
    ],
    watch: ["The list starts from when this page was added.", "Reading a page is not recorded. Changes, sign-ins and downloads are."],
    tour: [{ anchor: ".desk-add", title: "Filter", body: "Section, week or person.", side: "bottom" }, { anchor: ".desk-table", title: "Newest first", body: "Each line is one thing someone did.", side: "top" }, THEME_STEP],
  },
  team: {
    label: "The team",
    purpose: "Who can sign in, and what each person may do.",
    does: [
      { what: "Add a member", how: "Type their name and email, pick a role, then press Add member. They get a link to set a password." },
      { what: "Reset a password", how: "Press Reset password on their row. They get a new link." },
      { what: "Remove someone", how: "Press Remove and confirm. They can no longer sign in." },
    ],
    watch: ["Analysts use the chat. Reviewers see who drafts what and the downloaded Word files. Admins can do both and manage the team.", "Invited means a link went out and they have not set a password yet. Pending means no link went out: use Send invite."],
    tour: [
      { anchor: ".desk-add", title: "Add a member", body: "Name, email and role.", side: "bottom" },
      { anchor: ".desk-table", title: "Everyone with access", body: "Their role, whether they have signed up, and what you can do.", side: "top" },
      THEME_STEP,
    ],
  },
  downloads: {
    label: "Downloads",
    purpose: "Every Word file downloaded from here, kept as it was that day.",
    does: [{ what: "Get a file again", how: "Press Download on its row. A redraft does not change the files already listed." }],
    watch: ["A file taken before approval is marked as a draft for review inside it.", "The list starts from when this page was added."],
    tour: [{ anchor: ".desk-main .desk-card", title: "Newest first", body: "Date, section, week and the file.", side: "top" }, THEME_STEP],
  },
});

const HELP = { opener: null, step: 0, steps: [], onKey: null };
const pageKey = () => (!$("#screen").hidden ? $("#screen").dataset.page : $("#home").hidden ? (S.tool || "section") : "picker");
const onScreen = (n) => !!n && n.getClientRects().length > 0;
const find = (sel) => { try { return document.querySelector(sel); } catch { return null; } };
const reducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

// ---------- the panel ----------------------------------------------------------------------------------------------------

function closePanel() {
  $("#aid-root")?.remove();
  document.removeEventListener("keydown", HELP.onKey);
  HELP.opener?.focus?.();
  HELP.opener = null;
}

function openPanel(key = pageKey()) {
  closePanel();
  const aid = AIDS[key];
  HELP.opener = document.activeElement;
  const close = el("button", { type: "button", class: "aid-x", "aria-label": "Close the job aid", onclick: closePanel }, "×");
  const panel = el("aside", { class: "aid-panel", role: "dialog", "aria-modal": "true", "aria-labelledby": "aid-title", "aria-describedby": "aid-purpose" },
    el("div", { class: "aid-head" },
      el("div", {}, el("p", { class: "eyebrow" }, "Job aid"), el("h2", { id: "aid-title" }, aid.label)), close),
    el("div", { class: "aid-body" },
      el("p", { id: "aid-purpose" }, aid.purpose),
      el("h3", { class: "eyebrow" }, "What you can do here"),
      el("dl", {}, aid.does.map((d) => el("div", { class: "aid-do" }, el("dt", {}, d.what), el("dd", {}, d.how)))),
      el("h3", { class: "eyebrow" }, "Worth knowing"),
      el("ul", { class: "aid-watch" }, aid.watch.map((w) => el("li", {}, w)))),
    el("div", { class: "aid-foot" }, el("button", { type: "button", class: "primary wide", onclick: () => startTour(key) }, "Take a tour of this page")));
  const root = el("div", { id: "aid-root" }, el("div", { class: "aid-scrim", onclick: closePanel }), panel);
  document.body.append(root);
  HELP.onKey = (e) => {
    if (e.key === "Escape") return closePanel();
    if (e.key !== "Tab") return;
    const stops = [...panel.querySelectorAll("button, [href], input")].filter((n) => !n.disabled);
    const first = stops[0], last = stops[stops.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  };
  document.addEventListener("keydown", HELP.onKey);
  close.focus();
}

// ---------- the tour ----------------------------------------------------------------------------------------------------

const GAP = 12, EDGE = 8;
const fit = (v, span, within) => Math.min(Math.max(v, EDGE), Math.max(EDGE, within - span - EDGE));

// The side the step asks for when the tip fits there, else the side with the most room; always inside the window.
function place(t, tip, view, want = "bottom") {
  const room = { top: t.top, bottom: view.h - (t.top + t.height), left: t.left, right: view.w - (t.left + t.width) };
  const need = (s) => (s === "top" || s === "bottom" ? tip.h : tip.w) + GAP;
  const sides = ["bottom", "top", "right", "left"];
  const side = room[want] >= need(want) ? want : sides.reduce((b, s) => (room[s] - need(s) > room[b] - need(b) ? s : b), sides[0]);
  if (side === "top" || side === "bottom") {
    const top = side === "top" ? t.top - tip.h - GAP : t.top + t.height + GAP;
    return { top: fit(top, tip.h, view.h), left: fit(t.left + t.width / 2 - tip.w / 2, tip.w, view.w) };
  }
  const left = side === "left" ? t.left - tip.w - GAP : t.left + t.width + GAP;
  return { top: fit(t.top + t.height / 2 - tip.h / 2, tip.h, view.h), left: fit(left, tip.w, view.w) };
}

function endTour() {
  $("#tour-root")?.remove();
  window.removeEventListener("resize", HELP.onView);
  window.removeEventListener("scroll", HELP.onView, true);
  document.removeEventListener("keydown", HELP.onTourKey);
  HELP.opener?.focus?.();
  HELP.opener = null;
}

function startTour(key = pageKey()) {
  const opener = HELP.opener || document.activeElement;
  closePanel();
  endTour();
  HELP.opener = opener;
  HELP.steps = AIDS[key].tour.filter((s) => onScreen(find(s.anchor)));
  if (!HELP.steps.length) { HELP.opener = null; return; }   // nothing this tour points at is on screen: say nothing
  HELP.step = 0;
  const spot = el("div", { class: "tour-spot", "aria-hidden": "true" });
  const tip = el("div", { class: "tour-tip", role: "dialog", "aria-labelledby": "tour-title", "aria-describedby": "tour-body", tabindex: "-1" });
  tip.addEventListener("click", (e) => e.stopPropagation());
  const root = el("div", { id: "tour-root", class: "tour-cover", onclick: endTour }, spot, tip);
  document.body.append(root);

  const show = async (scroll) => {
    // a step can disappear while the tour runs (a card is answered), so the list is read again each time
    const steps = AIDS[key].tour.filter((s) => onScreen(find(s.anchor)));
    if (!steps.length) return endTour();
    HELP.steps = steps;
    HELP.step = Math.min(Math.max(HELP.step, 0), steps.length - 1);
    const s = steps[HELP.step], node = find(s.anchor);
    if (scroll) {
      node.scrollIntoView({ block: "center", inline: "nearest", behavior: reducedMotion() ? "auto" : "smooth" });
      await new Promise((r) => setTimeout(r, reducedMotion() ? 0 : 260));
    }
    const b = node.getBoundingClientRect();
    Object.assign(spot.style, { top: `${b.top - 6}px`, left: `${b.left - 6}px`, width: `${b.width + 12}px`, height: `${b.height + 12}px` });
    const last = HELP.step === steps.length - 1;
    tip.replaceChildren(
      el("div", { class: "tour-top" }, el("h2", { id: "tour-title" }, s.title),
        el("button", { type: "button", class: "aid-x", "aria-label": "Close the tour", onclick: endTour }, "×")),
      el("p", { id: "tour-body" }, s.body),
      el("div", { class: "tour-bar" }, el("span", { "aria-live": "polite" }, `${HELP.step + 1} of ${steps.length}`),
        el("span", { class: "tour-btns" },
          el("button", { type: "button", class: "ghost", disabled: HELP.step === 0, onclick: () => { HELP.step--; show(true); } }, "Previous"),
          el("button", { type: "button", class: "primary", onclick: () => { if (last) endTour(); else { HELP.step++; show(true); } } }, last ? "Done" : "Next"))));
    const t = tip.getBoundingClientRect();
    const at = place({ top: b.top, left: b.left, width: b.width, height: b.height }, { w: t.width || 336, h: t.height || 180 },
      { w: innerWidth, h: innerHeight }, s.side);
    Object.assign(tip.style, { top: `${at.top}px`, left: `${at.left}px` });
    if (scroll) tip.focus();
  };
  HELP.onView = () => show(false);
  HELP.onTourKey = (e) => { if (e.key === "Escape") endTour(); };
  window.addEventListener("resize", HELP.onView);
  window.addEventListener("scroll", HELP.onView, true);
  document.addEventListener("keydown", HELP.onTourKey);
  show(true);
}

// The panel opens by itself once, on a first visit (it is the one place a new analyst learns what the page is for).
function firstVisitAid() {
  if (localStorage.getItem("cwa-aid-seen-v2")) return;
  localStorage.setItem("cwa-aid-seen-v2", "1");
  openPanel();   // the aid for the page they landed on, which an emailed link makes a section
}
