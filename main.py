import os, json, sqlite3, time, logging
from contextlib import contextmanager
from typing import Any
import httpx
from fastapi import FastAPI, Request, HTTPException
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()
logging.basicConfig(level=logging.INFO)
log = logging.getLogger("ojee666")

VK_TOKEN = os.getenv("VK_GROUP_TOKEN", "")
VK_SECRET = os.getenv("VK_CALLBACK_SECRET", "")
VK_CONFIRMATION = os.getenv("VK_CONFIRMATION_CODE", "")
VK_GROUP_ID = os.getenv("VK_GROUP_ID", "")
VK_API_VERSION = os.getenv("VK_API_VERSION", "5.199")
MANAGER_ID = os.getenv("MANAGER_VK_ID", "")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
DB_PATH = os.getenv("DATABASE_PATH", "ojee666.sqlite3")

app = FastAPI(title="OJEE666 VK Bot", version="1.0.0")
ai = OpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY else None

@contextmanager
def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()

def init_db():
    with db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'new'
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            mode TEXT NOT NULL DEFAULT 'chat',
            updated_at INTEGER NOT NULL
        )""")

init_db()

def keyboard():
    buttons = [
        [{"action":{"type":"text","label":"🎵 Мои треки","payload":"{\"cmd\":\"tracks\"}"},"color":"primary"},
         {"action":{"type":"text","label":"💿 Релизы","payload":"{\"cmd\":\"releases\"}"},"color":"primary"}],
        [{"action":{"type":"text","label":"🙋 Задать вопрос","payload":"{\"cmd\":\"question\"}"},"color":"secondary"},
         {"action":{"type":"text","label":"💬 Менеджер","payload":"{\"cmd\":\"manager\"}"},"color":"secondary"}],
        [{"action":{"type":"text","label":"✍️ Оставить пожелание","payload":"{\"cmd\":\"feedback\"}"},"color":"positive"}]
    ]
    return json.dumps({"one_time": False, "buttons": buttons}, ensure_ascii=False)

async def vk(method: str, **params: Any):
    if not VK_TOKEN:
        raise RuntimeError("VK_GROUP_TOKEN is not configured")
    params.update({"access_token": VK_TOKEN, "v": VK_API_VERSION})
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.post(f"https://api.vk.com/method/{method}", data=params)
        r.raise_for_status()
        data = r.json()
    if "error" in data:
        raise RuntimeError(f"VK API error: {data['error']}")
    return data.get("response")

async def send(user_id: int, message: str, with_menu=False):
    params = {"user_id": user_id, "random_id": int(time.time_ns() % 2_000_000_000), "message": message}
    if with_menu:
        params["keyboard"] = keyboard()
    await vk("messages.send", **params)

def set_user_mode(user_id: int, mode: str):
    with db() as con:
        con.execute("INSERT INTO users(user_id,mode,updated_at) VALUES(?,?,?) "
                    "ON CONFLICT(user_id) DO UPDATE SET mode=excluded.mode, updated_at=excluded.updated_at",
                    (user_id, mode, int(time.time())))

def get_user_mode(user_id: int):
    with db() as con:
        row = con.execute("SELECT mode FROM users WHERE user_id=?", (user_id,)).fetchone()
        return row["mode"] if row else "chat"

def save_submission(user_id: int, kind: str, body: str):
    with db() as con:
        cur = con.execute("INSERT INTO submissions(user_id,kind,body,created_at) VALUES(?,?,?,?)",
                          (user_id, kind, body, int(time.time())))
        return cur.lastrowid

async def notify_manager(text: str):
    if MANAGER_ID:
        await send(int(MANAGER_ID), text)

SYSTEM_PROMPT = """Ты — официальный помощник музыкального артиста OJEE666 в сообщениях сообщества ВКонтакте.
Общайся на русском языке, дружелюбно, естественно, спокойно и без пафоса. Можно использовать немного уместных эмодзи.
Помогай с вопросами о музыке, релизах и сообществе. Не выдумывай факты, даты выхода, трек-листы, ссылки,
цены, договорённости и личные заявления артиста. Если данных не хватает — честно скажи, что уточнишь у менеджера.
Не выдавай себя за самого артиста. Не проси пароли, коды подтверждения или платёжные данные.
Если вопрос требует решения человека, предложи связаться с менеджером."""

async def ai_reply(user_text: str) -> str:
    if not ai:
        return "Спасибо за сообщение! ❤️ Пока автоматический ИИ-ответчик настраивается. Можешь оставить вопрос для менеджера — он обязательно посмотрит."
    try:
        result = ai.responses.create(
            model=OPENAI_MODEL,
            instructions=SYSTEM_PROMPT,
            input=user_text,
            max_output_tokens=350
        )
        return result.output_text.strip() or "Спасибо за сообщение! ❤️ Менеджер поможет разобраться."
    except Exception:
        log.exception("AI request failed")
        return "Спасибо за сообщение! ❤️ Сейчас не получилось подготовить ответ. Могу передать твой вопрос менеджеру."

async def handle_message(user_id: int, text: str, payload: dict):
    command = payload.get("cmd", "")
    mode = get_user_mode(user_id)

    if command == "tracks" or text.lower() in ("мои треки", "🎵 мои треки"):
        await send(user_id, "🎵 Здесь будет каталог треков OJEE666. Пришли менеджеру запрос, если ищешь конкретную песню.", True)
        return
    if command == "releases" or text.lower() in ("релизы", "💿 релизы"):
        await send(user_id, "💿 Здесь будут новости о релизах и альбомах OJEE666. Следи за публикациями сообщества, чтобы не пропустить премьеры.", True)
        return
    if command == "manager" or text.lower() in ("менеджер", "💬 менеджер"):
        set_user_mode(user_id, "manager")
        await send(user_id, "💬 Напиши одним сообщением, с чем нужна помощь. Я передам обращение менеджеру.")
        return
    if command == "feedback" or text.lower() in ("оставить пожелание", "✍️ оставить пожелание"):
        set_user_mode(user_id, "feedback")
        await send(user_id, "✍️ Напиши своё пожелание, идею или отзыв. Спасибо, что помогаешь делать сообщество лучше! ❤️")
        return
    if command == "question" or text.lower() in ("задать вопрос", "🙋 задать вопрос"):
        set_user_mode(user_id, "question")
        await send(user_id, "🙋 Напиши свой вопрос — я постараюсь помочь или передам его менеджеру.")
        return

    if mode in ("manager", "feedback", "question"):
        kind = {"manager":"Обращение менеджеру", "feedback":"Пожелание/отзыв", "question":"Вопрос"}[mode]
        submission_id = save_submission(user_id, kind, text)
        set_user_mode(user_id, "chat")
        await send(user_id, "Готово, сообщение принято ❤️ Спасибо! Передал его менеджеру. Если понадобится уточнение, он свяжется с тобой.")
        await notify_manager(f"📩 Новое обращение OJEE666 BOT\nТип: {kind}\nID заявки: #{submission_id}\nVK user ID: {user_id}\n\n{text}")
        return

    answer = await ai_reply(text)
    await send(user_id, answer, True)

@app.get("/health")
async def health():
    return {"status":"ok","service":"OJEE666 VK Bot"}

@app.post("/vk/callback")
async def callback(request: Request):
    body = await request.json()
    if VK_SECRET and body.get("secret") != VK_SECRET:
        raise HTTPException(status_code=403, detail="Invalid secret")

    event = body.get("type")
    if event == "confirmation":
        return VK_CONFIRMATION
    if event == "message_new":
        obj = body.get("object", {}).get("message", {})
        user_id = obj.get("from_id")
        text = obj.get("text", "")
        payload_raw = obj.get("payload", "{}")
        try:
            payload = json.loads(payload_raw) if isinstance(payload_raw, str) else (payload_raw or {})
        except json.JSONDecodeError:
            payload = {}
        if user_id and user_id > 0:
            try:
                await handle_message(int(user_id), text, payload or {})
            except Exception:
                log.exception("Message handling failed")
                try:
                    await send(int(user_id), "Извини, произошла техническая ошибка. Попробуй ещё раз немного позже.")
                except Exception:
                    pass
    return "ok"
