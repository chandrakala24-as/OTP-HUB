"use strict";

/** Build an element: h("p", { class: "muted" }, "text", child). Text is never parsed as HTML. */
function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on") && typeof value === "function") el.addEventListener(key.slice(2), value);
    else if (key === "dataset") Object.assign(el.dataset, value);
    else el.setAttribute(key, value === true ? "" : String(value));
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

/** Call this ERP's own server. On 401 go back to the sign-in page. */
async function api(path, options = {}) {
  const init = { method: options.method || "GET", credentials: "same-origin", headers: {} };
  if (options.body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch {
    throw new Error("The ERP server can't be reached.");
  }
  let data = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (res.status === 401 && !options.noRedirect) {
    window.location.href = "/";
    throw new Error("Please sign in");
  }
  if (!res.ok) {
    const detail = data && data.detail;
    const message = typeof detail === "string" ? detail : Array.isArray(detail) ? "Please check the form and try again." : `Error ${res.status}`;
    const error = new Error(message);
    error.status = res.status;
    throw error;
  }
  return data;
}

/** 125 -> "2:05" */
function clock(seconds) {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function timeAgo(unixSeconds) {
  const d = new Date(unixSeconds * 1000);
  return d.toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
}

const STATUS = {
  awaiting_parent: { label: "Waiting for parent", tone: "info" },
  approved: { label: "Approved", tone: "ok" },
  expired: { label: "Code expired", tone: "warn" },
  locked: { label: "Locked", tone: "bad" },
  cancelled: { label: "Cancelled", tone: "muted" },
};

function statusPill(status) {
  const s = STATUS[status] || { label: status, tone: "muted" };
  return h("span", { class: `pill pill-${s.tone}` }, s.label);
}

async function signOut(role) {
  try {
    await api("/api/sign-out", { method: "POST", body: { role }, noRedirect: true });
  } finally {
    window.location.href = "/";
  }
}

async function showConfigBanner(container) {
  try {
    const cfg = await api("/api/config", { noRedirect: true });
    if (!cfg.hub_configured) {
      container.replaceChildren(
        h("div", { class: "banner banner-bad", role: "alert" },
          h("strong", {}, "Not connected to the OTP hub. "),
          "Set HUB_API_KEY for the demo ERP (see demo-erp/README.md), then restart it."),
      );
    }
    return cfg;
  } catch {
    return null;
  }
}
