"use strict";

const state = {
  passes: [],
  students: [],
  messages: {}, // gate pass id -> { text, tone }
  trails: {}, // gate pass id -> events, when the trail is open
  deadlines: {}, // gate pass id -> ms timestamp when the code expires
  lockDeadlines: {},
  busy: new Set(),
};

const EVENT_LABELS = {
  requested: "Code created by the OTP hub",
  sent: "Put in the parent's OTP section",
  delivered: "Parent opened the OTP section",
  verified: "Code verified: gate pass approved",
  locked: "Locked after too many wrong codes",
};

function eventLabel(e) {
  if (e.event === "failed") return e.detail && e.detail.reason === "wrong_code" ? `Wrong code typed (try ${e.detail.attempt || "?"})` : "Delivery failed";
  if (e.event === "expired") return e.detail && e.detail.reason === "replaced" ? "Replaced by a newer code" : "Code expired";
  return EVENT_LABELS[e.event] || e.event;
}

function localInputValue(date) {
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function setDefaultTimes(form) {
  const out = new Date();
  out.setMinutes(0, 0, 0);
  out.setHours(out.getHours() + 1);
  const back = new Date(out);
  back.setDate(back.getDate() + 2);
  back.setHours(18, 0, 0, 0);
  form.out_at.value = localInputValue(out);
  form.return_at.value = localInputValue(back);
}

// --- Rendering -----------------------------------------------------------------------------------

function step(done, text, extra) {
  return h("li", { class: done ? "step done" : "step" }, h("span", { class: "dot", "aria-hidden": "true" }, done ? "✓" : ""), h("span", {}, text, extra || ""));
}

function passCard(p) {
  const id = p.id;
  const busy = state.busy.has(id);
  const msg = state.messages[id];
  const open = p.status === "awaiting_parent" || p.status === "expired" || p.status === "locked";

  const body = [];
  if (p.status === "awaiting_parent") {
    body.push(
      h("ol", { class: "steps-mini" },
        step(true, `Code sent to ${p.parent}'s OTP section`),
        step(p.parent_seen, p.parent_seen ? "Parent has opened the OTP section" : "Waiting for the parent to open it"),
        step(false, "Code expires in ", h("span", { class: "countdown", dataset: { deadline: "code", id: String(id) } }, clock(p.expires_in))),
      ),
      h("form", { class: "verify", dataset: { id: String(id) }, onsubmit: (ev) => { ev.preventDefault(); verify(id, ev.currentTarget); } },
        h("label", { class: "label", for: `code-${id}` }, "Code from the parent"),
        h("div", { class: "verify-row" },
          h("input", {
            id: `code-${id}`, class: "code-input", name: "code", inputmode: "numeric", autocomplete: "one-time-code",
            maxlength: "7", placeholder: "6-digit code", required: true, "data-code-for": String(id), disabled: busy,
          }),
          h("button", { class: "btn btn-primary", type: "submit", disabled: busy }, "Verify & approve"),
        ),
        p.attempts_left !== null && p.attempts_left !== undefined
          ? h("p", { class: "hint" }, `${p.attempts_left} ${p.attempts_left === 1 ? "try" : "tries"} left for this code.`)
          : null,
      ),
    );
  } else if (p.status === "expired") {
    body.push(h("p", { class: "note note-warn" }, "The code expired before it was verified. Send a new code to the parent."));
  } else if (p.status === "locked") {
    body.push(
      h("p", { class: "note note-bad" },
        "Too many wrong codes. ",
        p.locked_for > 0
          ? ["A new code can be sent in ", h("span", { class: "countdown", dataset: { deadline: "lock", id: String(id) } }, clock(p.locked_for)), "."]
          : "You can send a new code now."),
    );
  } else if (p.status === "approved") {
    body.push(h("p", { class: "note note-ok" }, `Approved ${p.decided_at ? timeAgo(p.decided_at) : ""} with the parent's code.`));
  } else if (p.status === "cancelled") {
    body.push(h("p", { class: "note" }, "Cancelled by the hostel office."));
  }

  if (msg) body.push(h("p", { class: `msg msg-${msg.tone}`, role: "status" }, msg.text));

  const actions = [];
  if (open) {
    actions.push(h("button", { class: "btn btn-ghost btn-sm", type: "button", disabled: busy, onclick: () => resend(id) }, "Send new code"));
    actions.push(h("button", { class: "btn btn-ghost btn-sm btn-danger", type: "button", disabled: busy, onclick: () => cancel(id) }, "Cancel"));
  }
  const trailOpen = Object.prototype.hasOwnProperty.call(state.trails, id);
  actions.push(h("button", { class: "btn btn-link btn-sm", type: "button", "aria-expanded": trailOpen ? "true" : "false", onclick: () => toggleTrail(id) },
    trailOpen ? "Hide OTP hub trail" : "Show OTP hub trail"));

  let trail = null;
  if (trailOpen) {
    const events = state.trails[id];
    trail = events === null
      ? h("p", { class: "muted small" }, "Loading…")
      : events.length === 0
        ? h("p", { class: "muted small" }, "No code has been sent for this gate pass.")
        : h("ol", { class: "trail" }, events.map((e) => h("li", {}, h("span", { class: "trail-time" }, new Date(e.at).toLocaleTimeString()), eventLabel(e))));
  }

  return h("article", { class: `pass pass-${p.status}`, dataset: { id: String(id) } },
    h("div", { class: "pass-head" },
      h("div", {},
        h("h3", {}, p.student.name, h("span", { class: "muted" }, ` · Room ${p.student.room}`)),
        h("p", { class: "muted small" }, `${p.student.course} · Parent: ${p.parent}`),
      ),
      statusPill(p.status),
    ),
    h("dl", { class: "facts" },
      h("div", {}, h("dt", {}, "Leaving"), h("dd", {}, p.out)),
      h("div", {}, h("dt", {}, "Returning"), h("dd", {}, p.return)),
      h("div", {}, h("dt", {}, "Reason"), h("dd", {}, p.reason)),
    ),
    body,
    h("div", { class: "actions" }, actions),
    trail,
  );
}

function render() {
  const list = document.getElementById("passes");
  // Keep what the warden is typing across refreshes.
  const typed = {};
  for (const input of list.querySelectorAll("input[data-code-for]")) typed[input.dataset.codeFor] = input.value;
  const active = document.activeElement;
  const focusedId = active && active.dataset ? active.dataset.codeFor : undefined;
  const caret = focusedId ? active.selectionStart : null;

  if (state.passes.length === 0) {
    list.replaceChildren(h("div", { class: "empty card" },
      h("p", {}, h("strong", {}, "No gate passes yet.")),
      h("p", { class: "muted" }, "Create one on the left. The OTP hub will put a code in the parent's OTP section.")));
    return;
  }
  list.replaceChildren(...state.passes.map(passCard));
  for (const [id, value] of Object.entries(typed)) {
    const input = document.getElementById(`code-${id}`);
    if (input) input.value = value;
  }
  if (focusedId) {
    const input = document.getElementById(`code-${focusedId}`);
    if (input) {
      input.focus();
      if (caret !== null) input.setSelectionRange(caret, caret);
    }
  }
}

function tick() {
  const now = Date.now();
  for (const el of document.querySelectorAll(".countdown[data-deadline]")) {
    const source = el.dataset.deadline === "lock" ? state.lockDeadlines : state.deadlines;
    const deadline = source[el.dataset.id];
    if (!deadline) continue;
    const left = (deadline - now) / 1000;
    el.textContent = clock(left);
    el.classList.toggle("urgent", left < 60);
  }
}

// --- Data ----------------------------------------------------------------------------------------

function remember(passes) {
  const now = Date.now();
  for (const p of passes) {
    if (p.status === "awaiting_parent") state.deadlines[p.id] = now + p.expires_in * 1000;
    if (p.status === "locked") state.lockDeadlines[p.id] = now + p.locked_for * 1000;
  }
}

function replacePass(updated) {
  state.passes = state.passes.map((p) => (p.id === updated.id ? updated : p));
  remember([updated]);
}

async function refresh() {
  try {
    const { gate_passes } = await api("/api/warden/gate-passes");
    state.passes = gate_passes;
    remember(gate_passes);
    for (const id of Object.keys(state.trails)) loadTrail(Number(id), true);
    render();
    tick();
    document.getElementById("updated").textContent = `Updated ${new Date().toLocaleTimeString()}`;
  } catch (e) {
    document.getElementById("updated").textContent = e.message;
  }
}

async function withBusy(id, fn) {
  state.busy.add(id);
  render();
  try {
    await fn();
  } finally {
    state.busy.delete(id);
    render();
    tick();
  }
}

async function verify(id, form) {
  const code = form.code.value.trim();
  if (!/^\d{3}\s?\d{3}$/.test(code)) {
    state.messages[id] = { text: "Enter the 6-digit code the parent told you.", tone: "bad" };
    render();
    return;
  }
  await withBusy(id, async () => {
    try {
      const res = await api(`/api/warden/gate-passes/${id}/verify`, { method: "POST", body: { code } });
      state.messages[id] = { text: res.message, tone: res.ok ? "ok" : "bad" };
      replacePass(res.gate_pass);
      if (!res.ok) {
        const input = document.getElementById(`code-${id}`);
        if (input) input.value = "";
      }
    } catch (e) {
      state.messages[id] = { text: e.message, tone: "bad" };
    }
  });
  if (state.trails[id] !== undefined) loadTrail(id, true);
}

async function resend(id) {
  await withBusy(id, async () => {
    try {
      const res = await api(`/api/warden/gate-passes/${id}/resend`, { method: "POST" });
      state.messages[id] = { text: res.message, tone: "ok" };
      replacePass(res.gate_pass);
    } catch (e) {
      state.messages[id] = { text: e.message, tone: "bad" };
    }
  });
}

async function cancel(id) {
  if (!confirm("Cancel this gate pass? The parent's code will stop being shown.")) return;
  await withBusy(id, async () => {
    try {
      const res = await api(`/api/warden/gate-passes/${id}/cancel`, { method: "POST" });
      delete state.messages[id];
      replacePass(res.gate_pass);
    } catch (e) {
      state.messages[id] = { text: e.message, tone: "bad" };
    }
  });
}

async function loadTrail(id, quiet) {
  if (!quiet) {
    state.trails[id] = null;
    render();
  }
  try {
    const res = await api(`/api/warden/gate-passes/${id}/trail`);
    if (Object.prototype.hasOwnProperty.call(state.trails, id)) state.trails[id] = res.events;
  } catch (e) {
    if (Object.prototype.hasOwnProperty.call(state.trails, id)) state.trails[id] = [];
    state.messages[id] = { text: e.message, tone: "bad" };
  }
  render();
}

function toggleTrail(id) {
  if (Object.prototype.hasOwnProperty.call(state.trails, id)) {
    delete state.trails[id];
    render();
  } else {
    loadTrail(id, false);
  }
}

// --- Start ---------------------------------------------------------------------------------------

(async function init() {
  document.getElementById("signout").addEventListener("click", () => signOut("staff"));
  showConfigBanner(document.getElementById("banner"));
  const me = await api("/api/warden/me");
  document.getElementById("who").textContent = `${me.name} · ${me.title}`;
  state.students = me.students;

  const form = document.getElementById("new-pass");
  const select = document.getElementById("student");
  select.replaceChildren(...me.students.map((s) => h("option", { value: s.id }, `${s.name} (Room ${s.room})`)));
  const hint = () => {
    const s = state.students.find((x) => x.id === select.value);
    document.getElementById("parent-hint").textContent = s ? `${s.course}. The code goes to ${s.parent}.` : "";
  };
  select.addEventListener("change", hint);
  hint();
  setDefaultTimes(form);

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const msg = document.getElementById("form-msg");
    const button = document.getElementById("create-btn");
    if (!form.reason.value.trim() || !form.out_at.value || !form.return_at.value) {
      msg.className = "form-msg msg-bad";
      msg.textContent = "Fill in the reason and both times.";
      return;
    }
    button.disabled = true;
    msg.className = "form-msg";
    msg.textContent = "Sending…";
    try {
      const created = await api("/api/warden/gate-passes", {
        method: "POST",
        body: { student_id: select.value, reason: form.reason.value, out_at: form.out_at.value, return_at: form.return_at.value },
      });
      msg.className = "form-msg msg-ok";
      msg.textContent = `Code sent to ${created.parent}'s OTP section. Ask them for it, then type it on the gate pass.`;
      form.reason.value = "";
      state.passes = [created, ...state.passes.filter((p) => p.id !== created.id)];
      remember([created]);
      render();
      tick();
      setTimeout(() => {
        const input = document.getElementById(`code-${created.id}`);
        if (input) input.focus();
      }, 0);
    } catch (e) {
      msg.className = "form-msg msg-bad";
      msg.textContent = e.message;
    } finally {
      button.disabled = false;
    }
  });

  await refresh();
  setInterval(refresh, 4000);
  setInterval(tick, 1000);
})();
