import json
import os
import re
import time

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openai import OpenAI
from pydantic import BaseModel

import db
import tools

try:  # optional .env support for local runs
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# Provider: Hugging Face Inference Providers if HF_TOKEN is set, otherwise Groq.
HF_TOKEN = os.getenv("HF_TOKEN")
GROQ_KEY = os.getenv("GROQ_API_KEY")
CUSTOM_KEY = os.getenv("LLM_API_KEY")  # any OpenAI-compatible provider (also set LLM_BASE_URL + LLM_MODEL)
# Priority: custom > Groq (free, no card) > Hugging Face
API_KEY = CUSTOM_KEY or GROQ_KEY or HF_TOKEN
if CUSTOM_KEY:
    DEFAULT_BASE, DEFAULT_MODEL, PROVIDER = (os.getenv("LLM_BASE_URL", ""), "", "custom")
elif GROQ_KEY or not HF_TOKEN:
    DEFAULT_BASE, DEFAULT_MODEL, PROVIDER = (
        "https://api.groq.com/openai/v1", "llama-3.3-70b-versatile", "groq")
elif HF_TOKEN:
    DEFAULT_BASE, DEFAULT_MODEL, PROVIDER = (
        "https://router.huggingface.co/v1", "meta-llama/Llama-3.3-70B-Instruct", "huggingface")
MODEL = os.getenv("LLM_MODEL", DEFAULT_MODEL)
client = OpenAI(api_key=API_KEY or "missing", base_url=os.getenv("LLM_BASE_URL", DEFAULT_BASE))

MAX_STEPS = 6
HISTORY_LIMIT = 16
STARTED = time.time()
BASE = os.path.dirname(__file__)

app = FastAPI(title="Jarvis-lite")


class ChatIn(BaseModel):
    session_id: str
    message: str
    city: str | None = None  # user's city, used for "what's the weather today"


class ApprovalIn(BaseModel):
    approve: bool


class TaskIn(BaseModel):
    title: str
    due: str | None = None


def system_prompt(session_id):
    n = tools.now()
    prefs = db.query("SELECT key, value FROM preferences WHERE session_id=?", (session_id,))
    pref_text = "; ".join(f"{p['key']}: {p['value']}" for p in prefs) or "none yet"
    return (
        "You are Jarvis, a voice-first executive assistant for busy business owners.\n"
        f"Current date/time: {n.strftime('%A %d %B %Y, %I:%M %p')} ({tools.TZ}).\n"
        f"Known user preferences: {pref_text}.\n"
        "Rules:\n"
        "- Your replies are SPOKEN aloud. Keep them short and natural: 1-3 sentences, no markdown, "
        "no bullet symbols, no emojis, no URLs read out.\n"
        "- Reply in the language the user speaks (English, Urdu, or Roman Urdu).\n"
        "- Use tools to actually do things. Do not claim you did something unless a tool succeeded.\n"
        "- Resolve relative dates ('tomorrow', 'Friday') from the current date above and pass ISO "
        "dates to tools.\n"
        "- For multi-step requests, call several tools in order, then summarise the result.\n"
        "- Emails are drafts only: after draft_email, tell the user to review and approve it on screen. "
        "Never say it was sent.\n"
        "- When the user shares a lasting fact about themselves, call remember_preference.\n"
        "- If a tool returns an error, say so plainly and suggest a fix."
    )


def load_history(session_id):
    rows = db.query(
        "SELECT role, content FROM messages WHERE session_id=? ORDER BY id DESC LIMIT ?",
        (session_id, HISTORY_LIMIT),
    )
    return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]


DEFAULT_CITY = os.getenv("DEFAULT_CITY", "Hyderabad")
_BLOCK = r"\b(email|draft|remind|expense|spent|note|schedule|calculate|search|meeting|add|save|create|complete|finish|delete)\b"


def local_reply(session_id, text, city):
    """Basic brain: answers simple things WITHOUT any API key (and without using API quota).
    Returns None when the request needs the AI. Result: {reply, tool?, args?, result?, ok?}."""
    t = re.sub(r"[^\w\s']", " ", text.lower())
    t = re.sub(r"\s+", " ", t).strip()
    words = t.split()
    if not words or len(words) > 10 or re.search(_BLOCK, t):
        return None
    n = tools.now()
    part = "Good morning" if n.hour < 12 else "Good afternoon" if n.hour < 17 else "Good evening"

    greet = re.match(r"^(hi+|hello+|hey+|yo|salam|salaam|assalam o alaikum|assalamualaikum|assalam u alaikum|aoa|"
                     r"good morning|good afternoon|good evening)\b", t)
    how = re.search(r"\b(how are you|how r u|how are u|your health|are you ok|are you okay)\b", t)
    how_ur = re.search(r"\b(kaise ho|kese ho|kaisay ho|kya haal|kia haal|aap kaise)\b", t)

    # --- greeting / how are you
    if greet or how or how_ur:
        if how_ur:
            return {"reply": "Walaikum assalam! Main bilkul theek hoon, shukriya. Aap ki kya madad kar sakta hoon?"}
        if greet and re.search(r"salam|salaam|alaikum|aoa", t) and not how:
            return {"reply": "Walaikum assalam! Main Jarvis hoon. Aap ki kya madad kar sakta hoon?"}
        parts = []
        if greet:
            parts.append(f"{part}!")
        if how:
            parts.append("I'm running at full power, thank you for asking.")
        elif greet:
            parts.append(f"I'm Jarvis, your assistant. It's {n.strftime('%I:%M %p')} right now.")
        parts.append("How can I help you today?")
        return {"reply": " ".join(parts)}

    # --- weather today
    if re.search(r"\b(weather|mausam|temperature|forecast)\b", t):
        m = re.search(r"\b(?:in|for|at|of)\s+([a-z][a-z ]{1,28}?)(?:\s+(?:today|now|right now|tomorrow|please))?$", t)
        place = m.group(1).strip() if m else city
        args = {"city": place}
        try:
            res = tools.get_weather("local", place)
        except Exception:
            return {"reply": "I couldn't reach the weather service. Please check your internet and try again.",
                    "tool": "get_weather", "args": args, "result": {"error": "network"}, "ok": False}
        if "error" in res:
            return {"reply": f"I couldn't find a city called {place}.", "tool": "get_weather",
                    "args": args, "result": res, "ok": False}
        reply = (f"In {res['city']} it is {round(res['now_c'])} degrees Celsius right now with {res['conditions']}. "
                 f"Today's high is {round(res['today_high_c'])} and the low is {round(res['today_low_c'])}, "
                 f"with a {res['rain_chance_pct']} percent chance of rain.")
        return {"reply": reply, "tool": "get_weather", "args": args, "result": res, "ok": True}

    # --- time / date
    if re.search(r"\bwhat'?s the (time|date)\b|\bwhat time\b|\btime is it\b|\bwhat day\b|\bwhat date\b|\btoday'?s date\b", t):
        return {"reply": f"It's {n.strftime('%I:%M %p')} on {n.strftime('%A, %d %B %Y')}.",
                "tool": "get_datetime", "args": {}, "result": tools.get_datetime(session_id), "ok": True}

    # --- open tasks
    if re.search(r"\b(my tasks|open tasks|pending tasks|todo list|to do list|show tasks|list tasks|show my tasks)\b", t):
        rows = tools.list_tasks(session_id, "open")["tasks"]
        if not rows:
            reply = "You have no open tasks."
        else:
            first = ", ".join(r["title"] for r in rows[:3])
            reply = f"You have {len(rows)} open task{'s' if len(rows) != 1 else ''}. Latest: {first}."
        return {"reply": reply, "tool": "list_tasks", "args": {"status": "open"}, "result": {"tasks": rows}, "ok": True}

    # --- small talk
    if re.match(r"^(thanks|thank you|shukriya|shukria)\b", t):
        return {"reply": "You're welcome!"}
    if re.match(r"^(bye|goodbye|good night|allah hafiz|khuda hafiz)\b", t):
        return {"reply": "Goodbye! I'll be here whenever you need me."}
    if re.search(r"\b(who are you|what can you do|your name)\b", t):
        return {"reply": "I'm Jarvis, your voice assistant. I manage tasks, notes and expenses, check the weather, "
                         "search the web, do calculations, and draft emails for your approval."}
    return None


def run_agent_stream(session_id, user_text, city=None):
    """Generator: yields events the UI uses to animate the HUD in real time."""
    # 1) Basic brain first: instant, free, works with no API key
    local = local_reply(session_id, user_text, city or DEFAULT_CITY)
    if local:
        yield {"type": "status", "state": "thinking"}
        if local.get("tool"):
            cid = "local-1"
            yield {"type": "tool_start", "id": cid, "tool": local["tool"], "args": local["args"]}
            yield {"type": "tool_end", "id": cid, "tool": local["tool"], "ok": local.get("ok", True),
                   "ms": 0, "result": local["result"]}
        db.execute("INSERT INTO messages (session_id, role, content) VALUES (?,?,?)", (session_id, "user", user_text))
        db.execute("INSERT INTO messages (session_id, role, content) VALUES (?,?,?)", (session_id, "assistant", local["reply"]))
        yield {"type": "final", "reply": local["reply"], "approvals": [], "ms": 0}
        return

    # 2) Everything else needs the AI
    if not API_KEY:
        yield {"type": "error", "message": "No AI key is set, so I can only do basic things: greetings, "
               "weather, time, and your open tasks. Add GROQ_API_KEY to .env and restart for everything else."}
        return

    messages = [{"role": "system", "content": system_prompt(session_id)}]
    messages += load_history(session_id)
    messages.append({"role": "user", "content": user_text})

    approvals, reply = [], ""
    started = time.time()

    try:
        for _ in range(MAX_STEPS):
            yield {"type": "status", "state": "thinking"}
            resp = client.chat.completions.create(
                model=MODEL, messages=messages, tools=tools.TOOLS, tool_choice="auto", temperature=0.3,
            )
            msg = resp.choices[0].message

            if not msg.tool_calls:
                # reasoning models may leak <think>...</think>; never speak that aloud
                reply = re.sub(r"<think>.*?</think>", "", msg.content or "", flags=re.S).strip()
                break

            messages.append({
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {"id": tc.id, "type": "function",
                     "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in msg.tool_calls
                ],
            })
            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                call_id = tc.id
                yield {"type": "tool_start", "id": call_id, "tool": tc.function.name, "args": args}
                t0 = time.time()
                result = tools.run_tool(tc.function.name, args, session_id)
                ms = int((time.time() - t0) * 1000)
                failed = isinstance(result, dict) and "error" in result
                yield {"type": "tool_end", "id": call_id, "tool": tc.function.name,
                       "ok": not failed, "ms": ms, "result": result}
                if isinstance(result, dict) and result.get("status") == "awaiting_user_approval":
                    approvals.append({"id": result["approval_id"], "kind": "email", **args})
                messages.append({
                    "role": "tool", "tool_call_id": call_id,
                    "content": json.dumps(result, default=str)[:6000],
                })
        else:
            reply = "I ran out of steps before finishing. Please try a smaller request."
    except Exception as e:  # LLM / network failure
        err = str(e)
        if "402" in err:
            msg = (f"The {PROVIDER} account is out of free credits. Use a free Groq key: set "
                   "GROQ_API_KEY in .env and restart.")
        elif "429" in err:
            msg = "Rate limit reached on the free tier. Wait a minute and try again."
        elif "401" in err or "403" in err:
            msg = f"The {PROVIDER} API key was rejected. Check the key in .env."
        else:
            msg = f"LLM error: {err}"
        yield {"type": "error", "message": msg}
        return

    reply = reply or "Done."
    db.execute("INSERT INTO messages (session_id, role, content) VALUES (?,?,?)", (session_id, "user", user_text))
    db.execute("INSERT INTO messages (session_id, role, content) VALUES (?,?,?)", (session_id, "assistant", reply))
    yield {"type": "final", "reply": reply, "approvals": approvals, "ms": int((time.time() - started) * 1000)}


def _ndjson(gen):
    for event in gen:
        yield json.dumps(event, default=str) + "\n"


# ------------------------------------------------------------------ API
@app.post("/api/chat/stream")
def chat_stream(body: ChatIn):
    if not body.message.strip():
        raise HTTPException(400, "Empty message")
    return StreamingResponse(
        _ndjson(run_agent_stream(body.session_id, body.message.strip(), body.city)),
        media_type="application/x-ndjson",
    )


@app.get("/api/approvals")
def pending_approvals(session_id: str):
    rows = db.query(
        "SELECT * FROM approvals WHERE session_id=? AND status='pending' ORDER BY id DESC", (session_id,)
    )
    return {"approvals": [{"id": r["id"], "kind": r["kind"], **json.loads(r["payload"])} for r in rows]}


@app.post("/api/approvals/{approval_id}")
def resolve_approval(approval_id: int, body: ApprovalIn, session_id: str):
    row = db.query_one(
        "SELECT * FROM approvals WHERE id=? AND session_id=? AND status='pending'", (approval_id, session_id)
    )
    if not row:
        raise HTTPException(404, "Approval not found or already handled")
    status = "approved" if body.approve else "rejected"
    db.execute("UPDATE approvals SET status=? WHERE id=?", (status, approval_id))
    out = {"status": status}
    if body.approve:
        out["mailto"] = tools.mailto_link(json.loads(row["payload"]))
    return out


@app.get("/api/dashboard")
def dashboard(session_id: str):
    return {
        "tasks": db.query("SELECT * FROM tasks WHERE session_id=? ORDER BY status, id DESC LIMIT 50", (session_id,)),
        "expenses": db.query("SELECT * FROM expenses WHERE session_id=? ORDER BY id DESC LIMIT 20", (session_id,)),
        "expense_summary": tools.expense_summary(session_id, 7),
        "notes": db.query("SELECT * FROM notes WHERE session_id=? ORDER BY id DESC LIMIT 20", (session_id,)),
    }


@app.get("/api/status")
def status(session_id: str):
    def count(sql):
        return db.query_one(sql, (session_id,))["n"]
    return {
        "model": MODEL,
        "provider": PROVIDER,
        "storage": db.BACKEND,
        "key_set": bool(API_KEY),
        "tools": [t["function"]["name"] for t in tools.TOOLS],
        "messages": count("SELECT COUNT(*) AS n FROM messages WHERE session_id=?"),
        "tasks_open": count("SELECT COUNT(*) AS n FROM tasks WHERE session_id=? AND status='open'"),
        "tasks_done": count("SELECT COUNT(*) AS n FROM tasks WHERE session_id=? AND status='done'"),
        "approvals_pending": count("SELECT COUNT(*) AS n FROM approvals WHERE session_id=? AND status='pending'"),
        "uptime_s": int(time.time() - STARTED),
    }


@app.get("/api/weather")
def weather(city: str):
    try:
        return tools.get_weather("ui", city)
    except Exception:  # weather service unreachable: do not crash the page
        return {"error": "unreachable"}


@app.post("/api/tasks")
def create_task(body: TaskIn, session_id: str):
    return tools.add_task(session_id, body.title, body.due)


@app.post("/api/tasks/{task_id}/toggle")
def toggle_task(task_id: int, session_id: str):
    row = db.query_one("SELECT status FROM tasks WHERE id=? AND session_id=?", (task_id, session_id))
    if not row:
        raise HTTPException(404, "Task not found")
    db.execute("UPDATE tasks SET status=? WHERE id=?", ("open" if row["status"] == "done" else "done", task_id))
    return {"ok": True}


@app.get("/api/health")
def health():
    return {"ok": True, "model": MODEL, "provider": PROVIDER, "storage": db.BACKEND, "key_set": bool(API_KEY)}


STATIC_DIR = os.path.join(BASE, "static")
if os.path.isdir(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index():
    page = os.path.join(STATIC_DIR, "index.html")
    if not os.path.exists(page):
        raise HTTPException(404, "UI files are missing from this deployment.")
    return FileResponse(page)
