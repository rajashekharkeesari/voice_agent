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

## Deploying on AWS EC2 (Docker Compose)
```
Browser --HTTPS--> Caddy (web container, ports 80/443)
   |-- static UI (Next.js export)
   +-- /api/*, /start, /webhooks/* --> backend container (port 7860 + MCP on 127.0.0.1:8000)
```
1. Copy `.env.ec2.example` to `.env` (for `DOMAIN`) and configure `backend/.env` (`GNANI_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `sql_connection`, LiveKit keys).
2. Build and start both containers on EC2:
   ```bash
   git pull origin main && docker compose up -d --build backend web
   ```
3. Verify health at `https://<your-domain>/status` (returns `{"status": "ready", ...}`).
