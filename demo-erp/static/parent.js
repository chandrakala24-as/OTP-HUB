"use strict";

const state = { codes: [], passes: [], offsetMs: 0, tab: "home", seen: new Set(), firstLoad: true };

function showTab(tab) {
  state.tab = tab;
  for (const button of document.querySelectorAll(".nav-item")) {
    if (button.dataset.tab === tab) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  for (const section of document.querySelectorAll(".tab")) section.hidden = section.id !== `tab-${tab}`;
  if (tab === "otp") for (const c of state.codes) state.seen.add(c.request_id);
  renderBadge();
}

function tabFromHash() {
  const tab = location.hash.slice(1);
  return ["home", "otp", "passes"].includes(tab) ? tab : "home";
}

function secondsLeft(code) {
  return code.expires_at - (Date.now() + state.offsetMs) / 1000;
}

function spaced(code) {
  return code.length === 6 ? `${code.slice(0, 3)} ${code.slice(3)}` : code;
}

function renderBadge() {
  const badge = document.getElementById("otp-badge");
  const count = state.codes.length;
  badge.hidden = count === 0;
  badge.textContent = String(count);
  badge.classList.toggle("badge-new", state.codes.some((c) => !state.seen.has(c.request_id)));

  const callout = document.getElementById("otp-callout");
  if (count === 0) {
    callout.replaceChildren();
    return;
  }
  callout.replaceChildren(
    h("div", { class: "callout" },
      h("div", {},
        h("strong", {}, count === 1 ? "1 code is waiting for your approval." : `${count} codes are waiting for your approval.`),
        h("p", { class: "muted small" }, "The warden will ask you for it. Check what it is for first."),
      ),
      h("button", { class: "btn btn-primary", type: "button", onclick: () => { history.replaceState(null, "", "#otp"); showTab("otp"); } }, "Open OTP"),
    ),
  );
}

function renderCodes() {
  const box = document.getElementById("codes");
  if (state.codes.length === 0) {
    box.replaceChildren(h("div", { class: "empty card" },
      h("p", {}, h("strong", {}, "No codes right now.")),
      h("p", { class: "muted" }, "When the warden asks for your approval, the code appears here within a few seconds.")));
    return;
  }
  box.replaceChildren(...state.codes.map((c) => {
    const gp = c.gate_pass;
    return h("article", { class: "otp-card" },
      h("div", { class: "otp-top" },
        h("span", { class: "pill pill-info" }, c.purpose.charAt(0).toUpperCase() + c.purpose.slice(1)),
        h("span", { class: "muted small" }, "Expires in ", h("span", { class: "countdown", dataset: { rid: c.request_id } }, clock(secondsLeft(c)))),
      ),
      h("div", { class: "otp-code", "aria-label": `Code ${c.code.split("").join(" ")}` }, spaced(c.code)),
      c.message ? h("p", { class: "otp-msg" }, c.message) : null,
      gp
        ? h("dl", { class: "facts" },
          h("div", {}, h("dt", {}, "Student"), h("dd", {}, `${gp.student.name} (Room ${gp.student.room})`)),
          h("div", {}, h("dt", {}, "Leaving"), h("dd", {}, gp.out)),
          h("div", {}, h("dt", {}, "Returning"), h("dd", {}, gp.return)),
        )
        : null,
      h("p", { class: "otp-warn" }, "Only tell this code to the warden, and only if you approve. Never share it for anything else."),
    );
  }));
}

function renderPasses() {
  const box = document.getElementById("passes");
  if (state.passes.length === 0) {
    box.replaceChildren(h("p", { class: "muted" }, "No gate passes yet."));
    return;
  }
  box.replaceChildren(h("div", { class: "card table-card" }, h("table", { class: "table" },
    h("thead", {}, h("tr", {}, h("th", {}, "Student"), h("th", {}, "Leaving"), h("th", {}, "Returning"), h("th", {}, "Reason"), h("th", {}, "Status"))),
    h("tbody", {}, state.passes.map((p) => h("tr", {},
      h("td", {}, p.student.name), h("td", {}, p.out), h("td", {}, p.return), h("td", {}, p.reason), h("td", {}, statusPill(p.status))))),
  )));
}

function tick() {
  for (const el of document.querySelectorAll(".countdown[data-rid]")) {
    const code = state.codes.find((c) => c.request_id === el.dataset.rid);
    if (!code) continue;
    const left = secondsLeft(code);
    el.textContent = clock(left);
    el.classList.toggle("urgent", left < 60);
  }
  // Drop codes whose time is up, without waiting for the next refresh.
  const live = state.codes.filter((c) => secondsLeft(c) > 0);
  if (live.length !== state.codes.length) {
    state.codes = live;
    renderCodes();
    renderBadge();
  }
}

async function refresh() {
  try {
    const [otp, passes] = await Promise.all([api("/api/parent/otp"), api("/api/parent/gate-passes")]);
    // Count down from the hub's clock, not this computer's.
    state.offsetMs = otp.server_time * 1000 - Date.now();
    const before = new Set(state.codes.map((c) => c.request_id));
    state.codes = otp.codes;
    state.passes = passes.gate_passes;
    if (state.tab === "otp" && !document.hidden) for (const c of state.codes) state.seen.add(c.request_id);
    const arrived = state.codes.some((c) => !before.has(c.request_id));
    if (arrived && !state.firstLoad) document.title = "New code · Parent portal";
    state.firstLoad = false;
    renderCodes();
    renderPasses();
    renderBadge();
    tick();
    document.getElementById("otp-updated").textContent = `Checked ${new Date().toLocaleTimeString()}. This page checks for new codes every few seconds.`;
  } catch (e) {
    document.getElementById("otp-updated").textContent = e.message;
  }
}

(async function init() {
  document.getElementById("signout").addEventListener("click", () => signOut("parent"));
  // The address shows the open section (#otp), so Back, reload and bookmarks land on it.
  for (const button of document.querySelectorAll(".nav-item")) {
    button.addEventListener("click", () => {
      history.replaceState(null, "", `#${button.dataset.tab}`);
      showTab(button.dataset.tab);
    });
  }
  window.addEventListener("hashchange", () => showTab(tabFromHash()));
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) document.title = "Parent portal · Greenfield College ERP";
  });
  showConfigBanner(document.getElementById("banner"));

  const me = await api("/api/parent/me");
  document.getElementById("who").textContent = me.name;
  document.getElementById("welcome").textContent = `Welcome, ${me.name}`;
  document.getElementById("children").replaceChildren(...me.children.map((c) =>
    h("section", { class: "card" },
      h("p", { class: "muted small" }, "Your ward"),
      h("h2", {}, c.name),
      h("p", { class: "muted" }, `${c.course} · Boys' Hostel A, Room ${c.room}`))));

  showTab(tabFromHash());
  await refresh();
  setInterval(refresh, 4000);
  setInterval(tick, 1000);
})();
