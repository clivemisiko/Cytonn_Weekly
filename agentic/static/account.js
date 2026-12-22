"use strict";

// Sign-in, set-password, and the Assignments and Admin screens. They sit over the chat, in the same colours.

let ME = null;
const json = (method, body) => ({ method, headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
const why = (err) => err?.card?.why || "That didn't work. Try again.";

function screen(page, ...content) {
  const s = $("#screen");
  closePanel();
  s.dataset.page = page;
  s.replaceChildren(...content);
  s.hidden = false;
  document.querySelector(".shell").inert = true;
  s.querySelector("input, select, button")?.focus();
}
function closeScreen() { closePanel(); $("#screen").hidden = true; document.querySelector(".shell").inert = false; }

// The tour and the light/dark switch, on every page that covers the chat.
function pageTools() {
  const label = () => $("#theme").textContent;
  const tour = el("button", { type: "button", class: "ghost screen-aid", "data-do": "tour" });
  tour.append($('.top-btn[data-do="tour"] svg').cloneNode(true), "Take a tour");   // the header's compass
  return [tour,
    el("button", { type: "button", class: "ghost screen-theme", onclick: (e) => { $("#theme").click(); e.target.textContent = label(); } }, label())];
}

function field(label, attrs) {
  const id = `f-${attrs.name}`;
  const input = el("input", { id, required: "", ...attrs });
  if (attrs.type !== "password") return el("label", { class: "auth-field", for: id }, label, input);
  // an eye button inside the field shows or hides what was typed; it keeps the caret and the text where they are
  const eye = el("button", { type: "button", class: "pw-toggle", "aria-label": "Show password", "aria-pressed": "false", title: "Show password" });
  eye.addEventListener("click", () => {
    const show = input.type === "password";
    const [start, end] = [input.selectionStart, input.selectionEnd];
    input.type = show ? "text" : "password";
    eye.setAttribute("aria-pressed", String(show));
    eye.setAttribute("aria-label", show ? "Hide password" : "Show password");
    eye.title = eye.getAttribute("aria-label");
    input.focus();
    try { input.setSelectionRange(start, end); } catch { /* not every input type has a selection */ }
  });
  return el("label", { class: "auth-field", for: id }, label, el("span", { class: "pw-wrap" }, input, eye));
}

function authPage(heading, lead, fields, button, onSubmit, ...after) {
  const note = el("p", { class: "auth-note", role: "alert" });
  const form = el("form", { class: "auth-form" }, el("h1", {}, heading), el("p", { class: "muted" }, lead), fields,
    note, el("button", { type: "submit", class: "primary" }, button), ...after);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    note.textContent = "";
    try { await onSubmit(Object.fromEntries(new FormData(form)), note); } catch (err) { note.textContent = why(err); }
  });
  screen("signin", el("div", { class: "auth" },
    el("div", { class: "auth-brand" }, el("span", { class: "mark", "data-mark": "" }), el("h2", {}, "Cytonn Weekly"),
      el("p", {}, "The week's report, drafted with you. Every figure checked, nothing sent before you approve it.")),
    form, el("div", { class: "auth-tools" }, pageTools())));
  drawMarks();
}

function signInPage(noAccounts) {
  authPage("Sign in", noAccounts ? "No account can sign in yet. On this computer, in the agentic folder, run: python accounts.py you@example.com \"Your Name\"" : "Use your Cytonn Weekly account.",
    [field("Email", { name: "email", type: "email", autocomplete: "username" }), field("Password", { name: "password", type: "password", autocomplete: "current-password" }),
      el("label", { class: "auth-keep" }, el("input", { type: "checkbox", name: "remember", checked: "" }), "Keep me signed in")],
    "Sign in", async (v) => {
      const got = await api("/api/auth/login", json("POST", { email: v.email, password: v.password, remember: v.remember === "on" }));
      sessionStorage.setItem("cwa-toast", `Signed in as ${got.user.name}`);
      sessionStorage.setItem("cwa-arrive", "1");
      $(".auth").classList.add("leaving");
      if (!matchMedia("(prefers-reduced-motion: reduce)").matches) await new Promise((r) => setTimeout(r, 420));
      location.assign(location.pathname === "/set-password" ? "/" : location.href);
    },
    el("button", { type: "button", class: "auth-link", onclick: forgotPage }, "Forgot your password?"));
}

function forgotPage() {
  authPage("Reset your password", "I'll email you a link if the address has an account.", [field("Email", { name: "email", type: "email" })],
    "Send the link", async (v, note) => { await api("/api/auth/forgot-password", json("POST", v)); toast("Check your email"); note.textContent = "If that address has an account, the link is on its way."; },
    el("button", { type: "button", class: "auth-link", onclick: () => signInPage(false) }, "Back to sign in"));
}

function setPasswordPage(token) {
  authPage("Set your password", "At least 8 characters.", [field("New password", { name: "password", type: "password", minlength: "8", autocomplete: "new-password" })],
    "Save and sign in", async (v) => {
      const got = await api("/api/auth/set-password", json("POST", { token, password: v.password }));
      sessionStorage.setItem("cwa-toast", "Password saved. You're signed in");
      location.assign("/");
    });
}

async function signOut(everywhere = false) {
  if (everywhere === true && !confirm("Sign out of every browser and computer you are signed in on, including this one?")) return;
  try { await api(everywhere === true ? "/api/auth/logout-all" : "/api/auth/logout", { method: "POST" }); } catch (err) { fail(err); return; }
  sessionStorage.setItem("cwa-toast", everywhere === true ? "Signed out everywhere" : "Signed out");
  location.assign("/");
}

// ---------- assignments and admin ------------------------------------------------------------------------------------------

function panel(page, heading, lead, ...content) {
  const tab = (key, text, open) => el("button", { type: "button", "aria-current": key === page ? "page" : false, onclick: open }, text);
  const tabs = [ME && ME.role !== "analyst" ? tab("assignments", "Assignments", assignmentsPage) : null,
    ME?.role === "admin" ? tab("team", "Team", adminPage) : null,
    ME?.role === "admin" ? tab("activity", "Activity", () => activityPage()) : null,
    ME ? tab("downloads", "Downloads", downloadsPage) : null].filter(Boolean);
  screen(page, el("div", { class: "desk" },
    el("header", { class: "desk-top" }, el("span", { class: "mark small", "data-mark": "" }), el("strong", {}, "Cytonn Weekly"),
      el("nav", { class: "desk-nav", "aria-label": "Pages" }, tabs),
      el("div", { class: "desk-tools" }, pageTools(),
        ME ? el("span", { class: "avatar", title: `${ME.name} · ${ME.role}`, role: "img", "aria-label": `${ME.name}, ${ME.role}` }, initialsOf(ME.name)) : null,
        ME?.role !== "reviewer" ? el("button", { type: "button", class: "ghost", onclick: closeScreen }, "Back to the chat") : null,
        ME ? el("button", { type: "button", class: "ghost", onclick: () => signOut() }, "Sign out") : null)),
    el("div", { class: "desk-hero" }, el("h1", {}, heading), el("p", {}, lead)),
    el("main", { class: "desk-main" }, ...content)));
  drawMarks();
}

const initialsOf = (name) => name.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
const longDay = (iso) => new Date(iso).toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });

async function downloadsPage() {
  let got;
  try { got = await api("/api/downloads"); } catch (err) { toast(why(err)); return; }
  const day = (iso, opts) => new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", ...opts });
  const rows = got.files.map((f) => el("tr", {},
    el("td", {}, day(f.at, { hour: "2-digit", minute: "2-digit" })), el("td", {}, f.title), el("td", {}, day(f.week)), el("td", {}, f.drafted_by || "–"),
    el("td", {}, el("div", { class: "desk-acts" }, el("a", { class: "ghost", href: `/api/downloads/${f.id}`, download: "", "aria-label": `Download ${f.name}` }, "Download")))));
  panel("downloads", "Downloads", "Every section Word file downloaded here, and every day's MMF ranking, newest first. A Word file is the version as it was that day.",
    rows.length ? el("div", { class: "desk-card" }, el("table", { class: "desk-table" },
      el("thead", {}, el("tr", {}, ["Downloaded", "Section", "Week ending", "Drafted by"].map((h) => el("th", { scope: "col" }, h)), el("th", { scope: "col" }, el("span", { class: "sr-only" }, "File")))), el("tbody", {}, rows)))
      : el("p", {}, "Nothing downloaded yet. A section's file appears here the first time you download it."));
}

async function assignmentsPage() {
  let got;
  try { got = await api("/api/assignments"); } catch (err) { toast(why(err)); return; }
  const cards = got.assignments.map((a) => {
    const select = el("select", { "aria-label": `Who drafts ${a.title}` }, el("option", { value: "" }, "Nobody yet"),
      got.analysts.map((u) => el("option", { value: u.email }, u.name)));
    select.value = (a.current_analyst || "").toLowerCase();
    select.addEventListener("change", async () => {
      try {
        const done = await api("/api/assignments", json("PUT", { assignments: { [a.slug]: select.value || null } }));
        loadPlan();
        const said = done.emailed.length ? `${a.title} assigned and the analyst emailed` : done.not_emailed.length ? `${a.title} assigned, but the email didn't send` : "Assignment saved";
        toast(said);
        show(done.emailed.length ? " · emailed" : done.not_emailed.length ? " · email didn't send" : "");
      } catch (err) { toast(why(err)); }
    });
    const state = el("p", { class: "desk-state" });
    const show = (sent = "") => {
      state.textContent = (select.value ? `With ${select.selectedOptions[0].textContent}` : "Waiting for someone") + (sent || "");
      state.classList.toggle("open", !select.value);
    };
    select.addEventListener("change", () => show());
    show();
    return el("div", { class: "desk-card" }, el("h3", {}, a.title), state, select);
  });
  panel("assignments", "Who drafts what", `For the week ending ${longDay(got.week_ending)}. The person you choose is emailed a link to the draft page.`,
    got.analysts.length ? null : el("p", { class: "why" }, "No analyst accounts yet. An admin adds them under Admin."), el("div", { class: "desk-grid" }, cards));
}

// The audit log, newest first. A section's name in it opens that week's trail: the same lines oldest first, and what was flagged.
const logTime = (iso) => new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
const logDay = (iso) => iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "–";

function logTable(entries, open) {
  const change = (e) => [e.before ? el("div", {}, el("small", {}, "Before: "), e.before) : null, e.after ? el("div", {}, el("small", {}, "After: "), e.after) : null];
  const rows = entries.map((e) => el("tr", {},
    el("td", {}, logTime(e.at)), el("td", {}, e.who || "–"), el("td", {}, e.action),
    el("td", {}, e.section && e.week && open ? el("button", { type: "button", class: "ghost", onclick: () => open(e.section, e.week), "aria-label": `Trail of ${title(e.section)}, week ending ${logDay(e.week)}` }, title(e.section)) : e.section ? title(e.section) : "–"),
    el("td", {}, logDay(e.week)), el("td", {}, e.detail, change(e))));
  return el("table", { class: "desk-table" }, el("thead", {}, el("tr", {}, ["When", "Who", "What", "Section", "Week ending", "Detail"].map((h) => el("th", { scope: "col" }, h)))), el("tbody", {}, rows));
}

async function activityPage(filter = {}) {
  const query = new URLSearchParams(Object.entries(filter).filter(([, v]) => v)).toString();
  let got;
  try { got = await api(`/api/activity?${query}`); } catch (err) { toast(why(err)); return; }
  const pick = (key, label, options) => {
    const select = el("select", { "aria-label": label }, el("option", { value: "" }, label), options.map(([value, text]) => el("option", { value }, text)));
    select.value = filter[key] || "";
    select.addEventListener("change", () => activityPage({ ...filter, [key]: select.value }));
    return select;
  };
  const sections = (S.plan?.sections || []).map((s) => [s.slug, s.title]);
  panel("activity", "Activity", "Who did what, and when. Open a section for that week's full trail.",
    el("div", { class: "desk-card" }, el("div", { class: "desk-add" },
      pick("section", "Every section", sections), pick("week", "Every week", got.weeks.map((w) => [w, `Week ending ${logDay(w)}`])),
      pick("who", "Everyone", got.people.map((n) => [n, n])), el("a", { class: "ghost", href: `/api/activity.csv?${query}`, download: "" }, "Export to a spreadsheet"),
      el("a", { class: "ghost", href: "/api/corrections.csv", download: "" }, "Corrections by section and week"))),
    el("div", { class: "desk-card" }, got.entries.length ? logTable(got.entries, trailPage) : el("p", {}, "Nothing recorded for this yet. The log starts from when this page was added.")));
}

async function trailPage(section, week) {
  let got;
  try { got = await api(`/api/activity/trail/${week}/${section}`); } catch (err) { toast(why(err)); return; }
  const flags = got.flagged.map((f) => el("li", {}, el("b", {}, f.ref), `: ${f.why}`, el("span", { class: f.resolution ? "tag" : "tag warn" }, f.resolution ? f.resolution.replace("_", " ") : "not answered")));
  panel("activity", `${title(section)}, week ending ${logDay(week)}`, got.decision ? `The latest draft was ${got.decision}.` : "The latest draft has not been approved or rejected.",
    el("div", { class: "desk-card" }, el("div", {}, el("button", { type: "button", class: "ghost", onclick: () => activityPage() }, "Back to all activity")), el("h3", {}, "What happened, oldest first"), got.entries.length ? logTable(got.entries) : el("p", {}, "Nothing recorded for this section and week.")),
    el("div", { class: "desk-card" }, el("h3", {}, `Flagged on the latest draft (${got.flagged.length})`), flags.length ? el("ul", {}, flags) : el("p", {}, "Nothing is flagged.")));
}

// Active means a password is set (the signed-in admin counts, their first password is typed at the machine); Invited means a link went out; Pending means none did.
const state = (u) => u.password_set_at || u.user_id === ME.user_id ? el("span", { class: "tag" }, "Active")
  : el("span", { class: "tag warn" }, u.invite_sent_at ? "Invited" : "Pending");

async function adminPage() {
  let got;
  try { got = await api("/api/auth/users"); } catch (err) { toast(why(err)); return; }
  const act = async (path, method, done) => { try { await api(path, { method }); toast(done); adminPage(); } catch (err) { toast(why(err)); } };
  const rows = got.users.map((u) => el("tr", {}, el("td", {}, el("div", { class: "desk-person" }, el("span", { class: "avatar", "aria-hidden": "true" }, initialsOf(u.name)),
      el("span", {}, el("b", {}, u.name), el("br"), el("small", {}, u.email)))), el("td", {}, el("span", { class: "tag" }, u.role)),
    el("td", {}, state(u)),
    el("td", {}, el("div", { class: "desk-acts" },
      u.password_set_at || u.user_id === ME.user_id ? null : el("button", { type: "button", class: "ghost", onclick: () => act(`/api/auth/users/${u.user_id}/resend-invite`, "POST", `Invite sent to ${u.name}`) }, u.invite_sent_at ? "Resend invite" : "Send invite"),
      el("button", { type: "button", class: "ghost", onclick: () => act(`/api/auth/users/${u.user_id}/reset-password`, "POST", `Reset link sent to ${u.name}`) }, "Reset password"),
      u.user_id !== ME.user_id ? el("button", { type: "button", class: "ghost", onclick: () => confirm(`Remove ${u.name}? They will no longer be able to sign in.`) && act(`/api/auth/users/${u.user_id}`, "DELETE", "Member removed") }, "Remove") : null))));
  const form = el("form", { class: "desk-add" }, field("Name", { name: "name" }), field("Email", { name: "email", type: "email" }),
    el("label", { class: "auth-field" }, "Role", el("select", { name: "role" }, ["analyst", "reviewer", "admin"].map((r) => el("option", { value: r }, r)))),
    el("button", { type: "submit", class: "primary" }, "Add member"));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try { await api("/api/auth/users", json("POST", Object.fromEntries(new FormData(form)))); toast("Member added"); adminPage(); } catch (err) { toast(why(err)); }
  });
  panel("team", "Team", "Add people by email; they get a link to set their password.", el("div", { class: "desk-card" }, el("h3", {}, "Add a member"), form),
    el("div", { class: "desk-card" }, el("h3", {}, `Members (${got.users.length})`), el("table", { class: "desk-table" }, el("thead", {}, el("tr", {}, ["Member", "Role", "Status", ""].map((h) => el("th", { scope: "col" }, h)))), el("tbody", {}, rows))));
}

// One row for who is signed in; everything else opens from it, so the foot of the rail stays quiet.
function accountMenu() {
  const link = (icon, text, onclick) => el("button", { type: "button", class: "rail-link", "data-icon": icon, onclick }, text);
  $("#theme").dataset.icon = "theme";
  const menu = el("details", { class: "account" },
    el("summary", {}, el("span", { class: "avatar", "aria-hidden": "true" }, initialsOf(ME.name)),
      el("span", { class: "who" }, el("b", {}, ME.name), el("small", {}, ME.role))),
    el("div", { class: "account-menu" }, ME.role === "admin" ? [link("assign", "Assignments", assignmentsPage), link("team", "Admin", adminPage), link("bars", "Activity", () => activityPage())] : null,
      $("#theme"), link("out", "Sign out", () => signOut()), link("out", "Sign out everywhere", () => signOut(true))));
  menu.addEventListener("click", (e) => { if (e.target.closest("button")) menu.open = false; });
  // a pop-up closes the usual ways: a click elsewhere, or Escape
  document.addEventListener("click", (e) => { if (!menu.contains(e.target)) menu.open = false; });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && menu.open) { menu.open = false; menu.querySelector("summary").focus(); } });
  $("#rail-account").replaceChildren(menu);
}

// ---------- the way in ------------------------------------------------------------------------------------------------------

async function enter() {
  const waiting = sessionStorage.getItem("cwa-toast");
  if (waiting) { sessionStorage.removeItem("cwa-toast"); setTimeout(() => toast(waiting), 50); }
  applyTheme(localStorage.getItem("cwa-theme") || "light");
  let s;
  try { s = await api("/api/session"); } catch (err) { return boot(); }   // boot shows the card for a server that isn't answering
  if (!s.sign_in) { await boot(); await reopen(); return firstVisitAid(); }
  const token = new URLSearchParams(location.search).get("token");
  if (location.pathname === "/set-password" && token) return setPasswordPage(token);
  if (!s.user) return signInPage(s.no_accounts);
  ME = s.user;
  if (sessionStorage.getItem("cwa-arrive")) { sessionStorage.removeItem("cwa-arrive"); $(".shell").classList.add("arriving"); }
  if (ME.role === "reviewer") return assignmentsPage();
  accountMenu();
  await boot();
  await reopen();
  firstVisitAid();
}

enter();
