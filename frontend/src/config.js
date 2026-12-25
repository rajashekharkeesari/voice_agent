// Where the voice bot is.
// Local development: empty, so requests go to this page's server and Vite proxies them to
// http://localhost:7860 (see vite.config.js).
// Deployed (Vercel): VITE_API_URL is the bot's address, e.g. https://voice-agent-bot.onrender.com
export const API_BASE = (import.meta.env.VITE_API_URL || "").replace(/\/+$/, "");

export const apiUrl = (path) => `${API_BASE}${path}`;
