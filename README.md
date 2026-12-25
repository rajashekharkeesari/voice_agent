# Voice Agent

A hospital voice assistant. You talk in the browser. The bot turns your speech
into text, an AI agent answers (using hospital tools), and the reply is spoken back.

```
Browser (:5173)  <-- WebRTC audio -->  Voice bot (:7860)  --- tools --->  MCP server (:8000)
                                       Gnani speech-to-text                 doctors, slots,
                                       LangGraph agent (Gemini)             appointments, patients
                                       Gnani text-to-speech                 |
                                                                            services -> repositories -> SQLite
```

## What you need
- Python 3.12 (the `voice_agent/` virtual environment already uses it) and Node.js 18+.
- Keys in `backend/.env`:
  - `GNANI_API_KEY` for speech to text and text to speech.
  - `GROQ_API_KEY` for the main AI model (`LLM_PROVIDER=groq`, `LLM_MODEL`).
  - `GEMINI_API_KEY` for the fallback model (`LLM_FALLBACK_PROVIDER=gemini`).
  - See `backend/.env.example`.

## First-time setup
Run from the project root (`voice_agent/`):
```powershell
.\voice_agent\Scripts\python.exe -m pip install -r backend\requirements-dev.txt   # app + pytest
copy backend\.env.example backend\.env                  # then fill in the keys
.\voice_agent\Scripts\python.exe -m backend.main        # create the database tables
.\voice_agent\Scripts\python.exe -m backend.db.seed     # add sample doctors, slots, patients
cd frontend; npm install; cd ..
```

## Run (3 terminals, from the project root)
```powershell
# 1) MCP tool server
.\voice_agent\Scripts\python.exe -m backend.mcp_server.mcp

# 2) Voice bot
.\voice_agent\Scripts\python.exe -m backend.pipecat.pipeline

# 3) Frontend
cd frontend; npm run dev
```
Open http://localhost:5173, click **Start**, allow the microphone, and talk.
Try: "I'm Raj Kumar, my number is 9876543210" (a sample patient).

## Tests
```powershell
.\voice_agent\Scripts\python.exe -m pytest
```

## Notes
- Start the MCP server first. If it is down, the agent still answers, but without tools.
- On Windows, WebRTC can be unreliable. If the connection fails, run the voice bot in WSL2.
- More detail: `backend/README.md` and `frontend/README.md`.

## Deploying (frontend on Vercel, bot on Render)
```
Browser --HTTPS--> Vercel (static frontend)
   |  /start, /sessions/{id}/api/offer, /api/sessions (HTTPS)
   +---------------> Render web service (Docker): voice bot on $PORT + tools server on 127.0.0.1:8000
   |  audio (WebRTC) through a TURN relay: Render accepts no incoming UDP
   +---------------> TURN server (e.g. Metered, Cloudflare)
```
The bot keeps a call open for minutes and loads voice-detection models, so it cannot run as
Vercel functions. `Dockerfile` + `start.sh` run both backend processes in one container.

1. **Database.** Create a Postgres database (Render Postgres or Neon) and copy its URL.
   Without one, the data lives in SQLite inside the container and is lost on every deploy.
   On first start, `start.sh` creates the tables and adds the sample data.
2. **TURN relay.** Create TURN credentials (Metered.ca has a free tier; Cloudflare Calls TURN
   also works). Write them as a JSON list, for example
   `[{"urls":"turn:global.relay.metered.ca:443?transport=tcp","username":"…","credential":"…"}]`.
3. **Render.** New → Blueprint → pick this repo (`render.yaml`). Enter the keys it asks for:
   `GNANI_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `sql_connection` (step 1),
   `PIPECAT_ICE_SERVERS` (step 2), and `PIPECAT_ALLOWED_ORIGINS` (the Vercel address from
   step 4; set it after step 4 if you don't know it yet). `SESSIONS_API_KEY` is generated:
   the Sessions page asks for it once. Plan: Free (it sleeps after 15 minutes
   without requests, so the first call waits about a minute; set `plan: starter` in
   `render.yaml` for an always-on bot).
4. **Vercel.** New Project → import this repo → Root Directory `frontend`. Add the environment
   variable `VITE_API_URL` = the Render address (e.g. `https://voice-agent-bot.onrender.com`). Deploy.
5. Put the Vercel address into `PIPECAT_ALLOWED_ORIGINS` on Render, and open the Vercel site.

Check the bot with `https://<render-address>/status` (answers `{"status": "ready", ...}`).
