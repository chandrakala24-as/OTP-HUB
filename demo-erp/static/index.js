"use strict";

async function signIn(personId, button) {
  // Open the tab now, while the click still counts as the user's, so pop-up blockers allow it.
  const tab = window.open("", "_blank");
  button.disabled = true;
  try {
    const { redirect } = await api("/api/sign-in", { method: "POST", body: { person_id: personId }, noRedirect: true });
    if (tab) tab.location.href = redirect;
    else window.location.href = redirect;
  } catch (e) {
    if (tab) tab.close();
    alert(e.message);
  } finally {
    button.disabled = false;
  }
}

function personButton(p, role) {
  const button = h("button", { class: "person", type: "button" },
    h("span", { class: `avatar avatar-${role}`, "aria-hidden": "true" }, p.name.replace(/^(Mr|Mrs|Ms|Dr)\.\s*/, "").charAt(0)),
    h("span", { class: "person-text" }, h("span", { class: "person-name" }, p.name), h("span", { class: "muted small" }, p.title)),
    h("span", { class: "person-go", "aria-hidden": "true" }, "Open ↗"),
  );
  button.addEventListener("click", () => signIn(p.id, button));
  return button;
}

(async function init() {
  const cfg = await showConfigBanner(document.getElementById("banner"));
  if (cfg) {
    document.getElementById("hub-link").replaceChildren(
      "Watch every step in the OTP hub dashboard: ",
      h("a", { href: cfg.hub_dashboard_url, target: "_blank", rel: "noopener" }, cfg.hub_dashboard_url),
      " → Logs.",
    );
  }
  const people = await api("/api/people", { noRedirect: true });
  document.getElementById("wardens").replaceChildren(...people.wardens.map((p) => personButton(p, "staff")));
  document.getElementById("parents").replaceChildren(...people.parents.map((p) => personButton(p, "parent")));
})();
