# J.A.R.V.I.S. Command Center (Jarvis-lite)

A voice-first AI executive assistant for business owners. You talk, it listens (speech-to-text),
decides which tools to call (agentic AI), does the work, and answers out loud (text-to-speech).
Everything runs on free tiers.

## What it does
- **Speech-to-text:** browser Web Speech API (Chrome/Edge). English, Urdu, Hindi, Arabic.
- **Voice replies:** browser speech synthesis, with a voice picker and speed control.
- **Agent with 13 tools:** tasks, notes, expenses, weather, web search, calculator,
  date/time, memory (preferences), and email drafts.
- **Human-in-the-loop:** the agent can only *draft* emails. You approve or decline on screen.
- **Live HUD:** the orb, waveform and "Current Operations" panel react in real time
  (listening, thinking, executing, speaking) using a streaming API.
- **Hands-free mode + wake word** ("Hey Jarvis") and a STOP button (or press Esc).

## Run locally
```bash
python -m venv .venv
.venv\Scripts\activate          # Windows   (Mac/Linux: source .venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env          # then paste your free Groq key into .env
uvicorn main:app --reload
```
Open http://localhost:8000 in **Chrome or Edge** and allow the microphone.

Free Groq key (no credit card): https://console.groq.com/keys

Hugging Face now requires pre-paid credits or PRO for most models, so it is only a fallback
(used when `GROQ_API_KEY` is empty). Any OpenAI-compatible provider also works via
`LLM_API_KEY`, `LLM_BASE_URL` and `LLM_MODEL`.

## Deploy free
Step-by-step guide for **GitHub + Neon (database) + Vercel**: see [DEPLOY.md](DEPLOY.md).
A free Hugging Face Space (Docker) also works. Set `GROQ_API_KEY` as a Secret, and `DATABASE_URL`
if you want data to survive restarts.

Storage: SQLite file locally. If `DATABASE_URL` (any Postgres) is set, the app uses Postgres instead.

## Architecture
```
Browser (HTML/JS HUD)
  mic -> SpeechRecognition -> text --POST /api/chat/stream--> FastAPI
                                                              |  agent loop (max 6 steps)
                                                              |  Hugging Face (or Groq) LLM + tool calling
                                                              v
                                                        tools.py -> SQLite or Postgres / Open-Meteo / DuckDuckGo
  <-- NDJSON events (thinking, tool_start, tool_end, final) --
  reply -> speechSynthesis -> speaker
```

## Files
- `main.py`: API + streaming agent loop
- `tools.py`: tool schemas and implementations (add new tools here)
- `db.py`: SQLite helpers
- `static/index.html`: the whole HUD frontend

## Add a new tool (3 steps)
1. Write a function `my_tool(session_id, ...)` in `tools.py`.
2. Add its schema with `_fn(...)` to `TOOLS`.
3. Add it to the `FUNCTIONS` list. The HUD picks it up automatically.
