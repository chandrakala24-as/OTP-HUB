import { useEffect, useState, type ReactNode } from "react";
import { api } from "../api";
import { Link, useRouter } from "../router";
import type { Admin, AlertRow, BlockedUser } from "../types";
import { Icon } from "./icons";

const NAV: { to: string; label: string; icon: keyof typeof Icon; count?: "alerts" | "blocked" }[] = [
  { to: "/", label: "Overview", icon: "overview" },
  { to: "/logs", label: "Logs", icon: "logs" },
  { to: "/apps", label: "Apps", icon: "apps" },
  { to: "/blocked", label: "Blocked users", icon: "blocked", count: "blocked" },
  { to: "/devices", label: "Devices", icon: "devices" },
  { to: "/alerts", label: "Alerts", icon: "alerts", count: "alerts" },
];

type Theme = "light" | "dark";

function currentTheme(): Theme {
  const set = document.documentElement.dataset.theme;
  if (set === "light" || set === "dark") return set;
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(currentTheme);
  const toggle = () => {
    const next: Theme = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem("mt-theme", next);
    } catch {
      /* storage blocked: the choice lasts for this visit */
    }
    setTheme(next);
  };
  return [theme, toggle];
}

/** Open alerts and current lockouts, refreshed every minute, for the nav badges. */
function useCounts(path: string): Record<"alerts" | "blocked", number> {
  const [counts, setCounts] = useState({ alerts: 0, blocked: 0 });
  useEffect(() => {
    let alive = true;
    const load = () =>
      Promise.all([api.get<AlertRow[]>("/admin/alerts"), api.get<BlockedUser[]>("/admin/blocked")])
        .then(([alerts, blocked]) => alive && setCounts({ alerts: alerts.length, blocked: blocked.length }))
        .catch(() => {});
    load();
    const timer = setInterval(load, 60_000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [path]);
  return counts;
}

export function Layout({ admin, onSignOut, children }: { admin: Admin; onSignOut: () => void; children: ReactNode }) {
  const { path } = useRouter();
  const [theme, toggleTheme] = useTheme();
  const counts = useCounts(path);
  const section = "/" + (path.split("/")[1] ?? "");

  return (
    <div className="shell">
      <a href="#main" className="skip-link">Skip to content</a>
      <nav className="sidebar" aria-label="Main">
        <div className="brand">
          <img src="/favicon.svg" width={28} height={28} alt="" />
          <div>
            MT OTP Hub
            <small>Admin dashboard</small>
          </div>
        </div>
        {NAV.map((item) => {
          const IconFn = Icon[item.icon];
          const count = item.count ? counts[item.count] : 0;
          return (
            <Link key={item.to} to={item.to} className="nav-link" current={section === item.to}>
              <IconFn size={17} />
              {item.label}
              {count > 0 && (
                <span className="nav-count num" aria-label={`${count} ${item.count === "alerts" ? "open" : "locked"}`}>
                  {count}
                </span>
              )}
            </Link>
          );
        })}
        <div className="sidebar-foot">
          <div className="who" title={admin.email}>
            {admin.name} · {admin.role === "admin" ? "Administrator" : "Viewer"}
          </div>
          <Link to="/account" className="nav-link" current={section === "/account"}>
            <Icon.account size={17} /> Your account
          </Link>
          <button className="nav-link" onClick={toggleTheme} aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}>
            {theme === "dark" ? <Icon.sun size={17} /> : <Icon.moon size={17} />}
            {theme === "dark" ? "Light theme" : "Dark theme"}
          </button>
          <button className="nav-link" onClick={onSignOut}>
            <Icon.signOut size={17} /> Sign out
          </button>
        </div>
      </nav>
      <main className="main" id="main" tabIndex={-1}>
        {children}
      </main>
    </div>
  );
}
