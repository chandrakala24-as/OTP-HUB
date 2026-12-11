import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In development the hub (Django) runs on :8000 (python manage.py runserver); the dashboard
// proxies to it so the session cookie stays same-origin, as it is in production, where the hub
// serves the built dashboard itself.
const hub = "http://localhost:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/admin": hub,
      "/v1": hub,
      "/healthz": hub,
      "/readyz": hub,
      "/docs": hub,
      "/openapi.json": hub,
    },
  },
  build: { sourcemap: false },
});
