import { defineConfig } from "vite";

// Dev server for the voice-agent frontend.
// The Pipecat bot runs separately (default dev runner at http://localhost:7860).
// Deployed, the frontend calls the bot directly at VITE_API_URL (see src/config.js).
const BOT = { target: "http://localhost:7860", changeOrigin: true };

export default defineConfig({
  server: {
    port: 5173,
    // Proxy the bot's endpoints to the Pipecat dev runner so the browser can
    // talk to the bot without CORS headaches during development:
    // /start (session + ICE servers), /sessions/{id}/api/offer (WebRTC offer), /api/sessions.
    proxy: {
      "/start": BOT,
      "/sessions": BOT,
      "/api": BOT,
    },
  },
  build: {
    target: "es2020",
    sourcemap: false,
  },
});
