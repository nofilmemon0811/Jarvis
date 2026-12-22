"""Agent tools. Each tool = a JSON schema (for the LLM) + a Python function."""
import ast
import json
import operator
import os
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

import db

TZ = ZoneInfo(os.getenv("APP_TZ", "Asia/Karachi"))


def now():
    return datetime.now(TZ)


# ---------------------------------------------------------------- tool functions
def get_datetime(session_id):
    n = now()
    return {"date": n.strftime("%A, %d %B %Y"), "time": n.strftime("%I:%M %p"), "timezone": str(TZ)}


def add_task(session_id, title, due=None):
    tid = db.insert(
        "INSERT INTO tasks (session_id, title, due) VALUES (?,?,?)", (session_id, title, due)
    )
    return {"task_id": tid, "title": title, "due": due, "status": "open"}


def list_tasks(session_id, status="open"):
    if status == "all":
        rows = db.query("SELECT * FROM tasks WHERE session_id=? ORDER BY id DESC", (session_id,))
    else:
        rows = db.query(
            "SELECT * FROM tasks WHERE session_id=? AND status=? ORDER BY id DESC", (session_id, status)
        )
    return {"tasks": rows}


def complete_task(session_id, task_id):
    row = db.query_one("SELECT id FROM tasks WHERE id=? AND session_id=?", (task_id, session_id))
    if not row:
        return {"error": f"Task {task_id} not found"}
    db.execute("UPDATE tasks SET status='done' WHERE id=?", (task_id,))
    return {"task_id": task_id, "status": "done"}


def add_note(session_id, text):
    nid = db.insert("INSERT INTO notes (session_id, text) VALUES (?,?)", (session_id, text))
    return {"note_id": nid, "saved": True}


def search_notes(session_id, query):
    rows = db.query(
        "SELECT * FROM notes WHERE session_id=? AND text LIKE ? ORDER BY id DESC LIMIT 10",
        (session_id, f"%{query}%"),
    )
    return {"notes": rows}


def log_expense(session_id, amount, category, description=""):
    eid = db.insert(
        "INSERT INTO expenses (session_id, amount, category, description) VALUES (?,?,?,?)",
        (session_id, float(amount), category.lower(), description),
    )
    return {"expense_id": eid, "amount": float(amount), "category": category.lower()}


def expense_summary(session_id, days=7):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=int(days))).strftime("%Y-%m-%d %H:%M:%S")
    rows = db.query(
        "SELECT category, SUM(amount) AS total, COUNT(*) AS count FROM expenses "
        "WHERE session_id=? AND created_at >= ? GROUP BY category ORDER BY total DESC",
        (session_id, cutoff),
    )
    rows = [{"category": r["category"], "total": round(float(r["total"]), 2), "count": int(r["count"])} for r in rows]
    return {"days": days, "grand_total": round(sum(r["total"] for r in rows), 2), "by_category": rows}


def remember_preference(session_id, key, value):
    db.execute(
        "INSERT INTO preferences (session_id, key, value) VALUES (?,?,?) "
        "ON CONFLICT(session_id, key) DO UPDATE SET value=excluded.value",
        (session_id, key, value),
    )
    return {"remembered": {key: value}}


WEATHER_CODES = {
    0: "clear sky", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog",
    51: "light drizzle", 61: "light rain", 63: "rain", 65: "heavy rain", 80: "rain showers",
    95: "thunderstorm",
}


def get_weather(session_id, city):
    geo = requests.get(
        "https://geocoding-api.open-meteo.com/v1/search",
        params={"name": city, "count": 1}, timeout=10,
    ).json()
    if not geo.get("results"):
        return {"error": f"City '{city}' not found"}
    g = geo["results"][0]
    w = requests.get(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude": g["latitude"], "longitude": g["longitude"],
            "current": "temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "timezone": "auto", "forecast_days": 1,
        },
        timeout=10,
    ).json()
    cur, day = w["current"], w["daily"]
    return {
        "city": g["name"], "country": g.get("country"),
        "now_c": cur["temperature_2m"], "humidity": cur["relative_humidity_2m"],
        "wind_kmh": cur["wind_speed_10m"],
        "conditions": WEATHER_CODES.get(cur["weather_code"], "unknown"),
        "today_high_c": day["temperature_2m_max"][0], "today_low_c": day["temperature_2m_min"][0],
        "rain_chance_pct": day["precipitation_probability_max"][0],
    }


def web_search(session_id, query):
    try:
        from ddgs import DDGS
    except ImportError:  # older package name
        from duckduckgo_search import DDGS
    with DDGS() as d:
        results = list(d.text(query, max_results=5))
    return {
        "results": [
            {"title": r.get("title"), "snippet": r.get("body"), "url": r.get("href")} for r in results
        ]
    }


_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.Pow: operator.pow, ast.USub: operator.neg,
    ast.Mod: operator.mod,
}


def _eval(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.left), _eval(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    raise ValueError("Unsupported expression")


def calculate(session_id, expression):
    try:
        return {"expression": expression, "result": _eval(ast.parse(expression, mode="eval").body)}
    except Exception as e:
        return {"error": str(e)}


def draft_email(session_id, to, subject, body):
    """Sensitive action: never executes directly. Creates an approval the user must confirm."""
    payload = {"to": to, "subject": subject, "body": body}
    aid = db.insert(
        "INSERT INTO approvals (session_id, kind, payload) VALUES (?,?,?)",
        (session_id, "email", json.dumps(payload)),
    )
    return {
        "status": "awaiting_user_approval",
        "approval_id": aid,
        "note": "Draft created. Tell the user to review and approve it on screen. It is NOT sent yet.",
    }


def mailto_link(payload):
    return f"mailto:{quote(payload['to'])}?subject={quote(payload['subject'])}&body={quote(payload['body'])}"


# ---------------------------------------------------------------- registry
def _fn(name, desc, props=None, required=None):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {"type": "object", "properties": props or {}, "required": required or []},
        },
    }


TOOLS = [
    _fn("get_datetime", "Get the current date, time and timezone. Use before resolving words like 'tomorrow'."),
    _fn("add_task", "Create a task or reminder.",
        {"title": {"type": "string"},
         "due": {"type": "string", "description": "Due date/time in ISO format, if the user gave one"}},
        ["title"]),
    _fn("list_tasks", "List the user's tasks.",
        {"status": {"type": "string", "enum": ["open", "done", "all"]}}),
    _fn("complete_task", "Mark a task as done.", {"task_id": {"type": "integer"}}, ["task_id"]),
    _fn("add_note", "Save a note or meeting notes for later.", {"text": {"type": "string"}}, ["text"]),
    _fn("search_notes", "Search saved notes by keyword.", {"query": {"type": "string"}}, ["query"]),
    _fn("log_expense", "Record a business expense.",
        {"amount": {"type": "number"},
         "category": {"type": "string", "description": "e.g. food, travel, supplies, salary"},
         "description": {"type": "string"}},
        ["amount", "category"]),
    _fn("expense_summary", "Summarise expenses by category over the last N days.",
        {"days": {"type": "integer"}}),
    _fn("remember_preference", "Store a lasting preference or fact about the user (name, language, working hours).",
        {"key": {"type": "string"}, "value": {"type": "string"}}, ["key", "value"]),
    _fn("get_weather", "Current weather and today's forecast for a city.",
        {"city": {"type": "string"}}, ["city"]),
    _fn("web_search", "Search the web for current information.", {"query": {"type": "string"}}, ["query"]),
    _fn("calculate", "Evaluate an arithmetic expression exactly.", {"expression": {"type": "string"}}, ["expression"]),
    _fn("draft_email", "Draft an email for the user. It is only a draft: the user must approve it on screen.",
        {"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"}},
        ["to", "subject", "body"]),
]

FUNCTIONS = {
    f.__name__: f
    for f in [
        get_datetime, add_task, list_tasks, complete_task, add_note, search_notes, log_expense,
        expense_summary, remember_preference, get_weather, web_search, calculate, draft_email,
    ]
}


def run_tool(name, args, session_id):
    fn = FUNCTIONS.get(name)
    if not fn:
        return {"error": f"Unknown tool {name}"}
    try:
        return fn(session_id, **args)
    except TypeError as e:
        return {"error": f"Bad arguments: {e}"}
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}
