import { useEffect, useState } from "react";
import { api, onSignedOut } from "./api";
import { Layout } from "./components/Layout";
import { Empty, PageHead } from "./components/ui";
import { Account } from "./pages/Account";
import { Alerts } from "./pages/Alerts";
import { AppDetail } from "./pages/AppDetail";
import { Apps } from "./pages/Apps";
import { Blocked } from "./pages/Blocked";
import { Devices } from "./pages/Devices";
import { Login } from "./pages/Login";
import { Logs } from "./pages/Logs";
import { Overview } from "./pages/Overview";
import { Link, match, useRouter } from "./router";
import type { Admin } from "./types";

const TITLES: Record<string, string> = {
  "/": "Overview",
  "/logs": "Logs",
  "/apps": "Apps",
  "/blocked": "Blocked users",
  "/devices": "Devices",
  "/alerts": "Alerts",
  "/account": "Your account",
};

export function App() {
  const [admin, setAdmin] = useState<Admin | null>(null);
  const [checked, setChecked] = useState(false);

  useEffect(() => {
    api
      .get<Admin>("/admin/me")
      .then(setAdmin)
      .catch(() => setAdmin(null))
      .finally(() => setChecked(true));
  }, []);
  useEffect(() => onSignedOut(() => setAdmin(null)), []);

  async function signOut() {
    try {
      await api.post("/admin/auth/logout");
    } finally {
      setAdmin(null);
    }
  }

  if (!checked) return <div className="boot" aria-busy="true" aria-label="Loading" />;
  if (!admin) return <Login onSignedIn={setAdmin} />;
  return (
    <Layout admin={admin} onSignOut={signOut}>
      <Routes admin={admin} />
    </Layout>
  );
}

function Routes({ admin }: { admin: Admin }) {
  const { path } = useRouter();
  const section = "/" + (path.split("/")[1] ?? "");
  useEffect(() => {
    document.title = `${TITLES[section] ?? "Not found"} · MT OTP Hub`;
  }, [section]);

  const app = match("/apps/:id", path);
  if (app) return <AppDetail key={app.id} id={app.id} admin={admin} />;
  switch (path.replace(/\/+$/, "") || "/") {
    case "/":
      return <Overview />;
    case "/logs":
      return <Logs />;
    case "/apps":
      return <Apps admin={admin} />;
    case "/blocked":
      return <Blocked admin={admin} />;
    case "/devices":
      return <Devices admin={admin} />;
    case "/alerts":
      return <Alerts />;
    case "/account":
      return <Account admin={admin} />;
    default:
      return (
        <>
          <PageHead title="Page not found" />
          <Empty>
            Nothing lives at this address. <Link to="/">Go to the overview</Link>.
          </Empty>
        </>
      );
  }
}
