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
  return el("label", { class: "auth-field", for: id }, label, el("input", { id, required: "", ...attrs }));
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
    [field("Email", { name: "email", type: "email", autocomplete: "username" }), field("Password", { name: "password", type: "password", autocomplete: "current-password" })],
    "Sign in", async (v) => {
      const got = await api("/api/auth/login", json("POST", v));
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
      await api("/api/auth/login", json("POST", { email: got.user.email, password: v.password }));
      sessionStorage.setItem("cwa-toast", "Password saved. You're signed in");
      location.assign("/");
    });
}

async function signOut() {
  try { await api("/api/auth/logout", { method: "POST" }); } catch (err) { fail(err); return; }
  sessionStorage.setItem("cwa-toast", "Signed out");
  location.assign("/");
}

// ---------- assignments and admin ------------------------------------------------------------------------------------------

function panel(page, heading, lead, ...content) {
  const tab = (key, text, open) => el("button", { type: "button", "aria-current": key === page ? "page" : false, onclick: open }, text);
  const tabs = [ME && ME.role !== "analyst" ? tab("assignments", "Assignments", assignmentsPage) : null,
    ME?.role === "admin" ? tab("team", "Team", adminPage) : null,
    ME ? tab("downloads", "Downloads", downloadsPage) : null].filter(Boolean);
  screen(page, el("div", { class: "desk" },
    el("header", { class: "desk-top" }, el("span", { class: "mark small", "data-mark": "" }), el("strong", {}, "Cytonn Weekly"),
      el("nav", { class: "desk-nav", "aria-label": "Pages" }, tabs),
      el("div", { class: "desk-tools" }, pageTools(),
        ME ? el("span", { class: "avatar", title: `${ME.name} · ${ME.role}`, role: "img", "aria-label": `${ME.name}, ${ME.role}` }, initialsOf(ME.name)) : null,
        ME?.role !== "reviewer" ? el("button", { type: "button", class: "ghost", onclick: closeScreen }, "Back to the chat") : null,
        ME ? el("button", { type: "button", class: "ghost", onclick: signOut }, "Sign out") : null)),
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
    el("div", { class: "account-menu" }, ME.role === "admin" ? [link("assign", "Assignments", assignmentsPage), link("team", "Admin", adminPage)] : null,
      $("#theme"), link("out", "Sign out", signOut)));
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
  if (!s.sign_in) { await boot(); return reopen(); }
  const token = new URLSearchParams(location.search).get("token");
  if (location.pathname === "/set-password" && token) return setPasswordPage(token);
  if (!s.user) return signInPage(s.no_accounts);
  ME = s.user;
  if (sessionStorage.getItem("cwa-arrive")) { sessionStorage.removeItem("cwa-arrive"); $(".shell").classList.add("arriving"); }
  if (ME.role === "reviewer") return assignmentsPage();
  accountMenu();
  await boot();
  await reopen();
}

enter();
