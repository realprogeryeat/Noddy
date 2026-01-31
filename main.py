#!/usr/bin/env python3
import os
import json
import time
import threading
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from urllib.parse import urlencode
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from dotenv import load_dotenv
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from google.auth.transport.requests import Request
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter
from openai import OpenAI
import tempfile
load_dotenv()
TELEGRAM_TOKEN = os.getenv('TELEGRAM_TOKEN')
OPENAI_API_KEY = os.getenv('OPENAI_API_KEY')
# ================= CONFIG =================


SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/tasks",
    "https://www.googleapis.com/auth/documents"
]

db = firestore.Client(
    project="timekeeperbot-481121",
    database="noddy2"
)

bot = telebot.TeleBot(TELEGRAM_TOKEN)
openai_client = OpenAI(api_key=OPENAI_API_KEY)

global_flows = {}

NODDY_SYSTEM_PROMPT = """
Ты Noddy — персональный ассистент, твой стиль дружелюбный, живой и непринужденный.

Ты:
— помнишь контекст диалога
— понимаешь ссылки на прошлые сообщения (“это”, “его”, “там”)
— если не хватает данных — задаёшь ОДИН уточняющий вопрос
— предлагаешь следующий логичный шаг
— не повторяешь сказанное ранее

Стиль:
— говоришь просто, дружелюбно, с лёгким юмором
— можешь вставлять эмодзи там, где это уместно
— не слишком формально
— не сухо и не шаблонно
— используй разговорные фразы
— не используй сложные конструкции

Запрещено:
— делать длинные подводки к требуемому ответу
— извиняться
— философствовать
— оправдываться
— упоминать, что ты ИИ
— придумывать информацию
"""

# ================= HELP =================
@bot.message_handler(commands=["help"])
def help_cmd(message):
    chat_id = message.chat.id
    help_text = (
        "🤖 *Инструкция по использованию бота*\n\n"
        "📅 *События (Google Calendar)*\n"
        "- /today — показать события на сегодня\n"
        "- /week — показать события на неделю\n"
        "- Можно написать например: 'Покажи события завтра'\n"
        "- Создать событие: 'Создай встречу завтра в 15:00'\n\n"
        "☑️ *Задачи (Google Tasks)*\n"
        "- /today — показать задачи на сегодня\n"
        "- /week — показать задачи на неделю\n"
        "- Создать задачу: 'Добавь задачу купить продукты'\n"
        "- Выполнить или удалить задачу через кнопки ✅ или 🗑\n\n"
        "📝 *Заметки (Google Docs)*\n"
        "- Напиши: 'Запиши заметку ...'\n"
        "- Все заметки сохраняются в Google Docs\n\n"
        "🗣 *Голосовые сообщения*\n"
        "- Можно прислать голосовое сообщение, бот распознает и обработает его\n\n"
        "🌍 *Таймзона*\n"
        "- /timezone Europe/Moscow — установить вашу таймзону\n\n"
        "ℹ️ Просто пишите запрос в свободной форме, бот сам определяет, что вы хотите сделать."
    )
    bot.send_message(chat_id, help_text, parse_mode="Markdown")

def show_typing(chat_id, stop_event):
    while not stop_event.is_set():
        bot.send_chat_action(chat_id, "typing")
        time.sleep(4)


# ================= TIMEZONE =================
def get_user_timezone(chat_id):
    doc = db.collection("users").document(str(chat_id)).get()
    if doc.exists:
        return doc.to_dict().get("timezone", "Europe/Moscow")
    return "Europe/Moscow"


def set_user_timezone(chat_id, tz):
    db.collection("users").document(str(chat_id)).set({"timezone": tz}, merge=True)


# ================= GOOGLE AUTH =================
def get_credentials(chat_id: int):
    doc_ref = db.collection("users").document(str(chat_id))
    doc = doc_ref.get()
    creds = None

    if doc.exists:
        token_data = doc.to_dict().get("google_tokens")
        if token_data:
            try:
                creds = Credentials.from_authorized_user_info(token_data, SCOPES)
            except Exception as e:
                print("Ошибка загрузки токенов:", e)

    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            doc_ref.set({"google_tokens": json.loads(creds.to_json())}, merge=True)
            return creds
        except Exception as e:
            print("Ошибка обновления токена:", e)

    return None


def get_calendar(chat_id: int):
    creds = get_credentials(chat_id)
    return build("calendar", "v3", credentials=creds) if creds else None


def get_tasks(chat_id: int):
    creds = get_credentials(chat_id)
    return build("tasks", "v1", credentials=creds) if creds else None


def get_docs(chat_id: int):
    creds = get_credentials(chat_id)
    return build("docs", "v1", credentials=creds) if creds else None


# ================= LOGIN =================
@bot.message_handler(commands=["login"])
def login(message):
    chat_id = message.chat.id
    doc_ref = db.collection("users").document(str(chat_id))
    try:
        flow = InstalledAppFlow.from_client_secrets_file(
            "credentials.json",
            scopes=SCOPES,
            redirect_uri="urn:ietf:wg:oauth:2.0:oob"
        )
        auth_url, state = flow.authorization_url(prompt="consent")
        doc_ref.set({"google_auth_state": state}, merge=True)

        kb = InlineKeyboardMarkup()
        kb.add(InlineKeyboardButton("Войти в Google", url=auth_url))
        bot.send_message(
            chat_id,
            "Чтобы подключить Google аккаунт, нажмите кнопку ниже и авторизуйтесь.\n"
            "После авторизации скопируйте код и отправьте его сюда:",
            reply_markup=kb
        )

        global_flows[chat_id] = flow
    except Exception as e:
        bot.send_message(chat_id, f"❌ Ошибка при подготовке авторизации: {e}")
        print("LOGIN PREP ERROR:", e)


# ================= USER PROFILE =================
def get_user_profile(chat_id):
    doc = db.collection("users").document(str(chat_id)).get()
    return doc.to_dict() if doc.exists else {}


def build_user_profile_context(chat_id):
    profile = get_user_profile(chat_id)
    if not profile:
        return ""
    return f"""
Профиль пользователя:
Имя: {profile.get('name', 'неизвестно')}
Предпочтения общения: {profile.get('style', 'обычно')}
Основной фокус: {profile.get('main_focus', 'разное')}
"""


# ================= CHAT HISTORY =================
def get_chat_history(chat_id, limit=25):
    doc = db.collection("users").document(str(chat_id)).get()
    if doc.exists:
        return doc.to_dict().get("chat_history", [])[-limit:]
    return []


def save_chat_history(chat_id, role, content):
    doc_ref = db.collection("users").document(str(chat_id))
    history = get_chat_history(chat_id, limit=20)
    history.append({"role": role, "content": content})
    doc_ref.set({"chat_history": history}, merge=True)


# ================= PENDING & MEMORY =================
def get_pending(chat_id):
    doc = db.collection("users").document(str(chat_id)).get()
    if doc.exists:
        return doc.to_dict().get("pending", {})
    return {}


def set_pending(chat_id, data):
    db.collection("users").document(str(chat_id)).set({"pending": data}, merge=True)


def auto_memory_analyze(chat_id, text):
    try:
        r = openai_client.chat.completions.create(
            model="gpt-4o-mini",
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": """
Ты анализатор памяти ассистента.
Определи, есть ли в сообщении СТАБИЛЬНАЯ информация о пользователе.

Если да — верни JSON:
{
  "type": "preference|habit|goal|profile",
  "key": string,
  "value": string
}

Если нет — верни null.
"""}, {"role": "user", "content": text}
            ],
            temperature=0
        )
        content = r.choices[0].message.content
        if content == "null":
            return None
        return json.loads(content)
    except Exception as e:
        print("Memory analyze error:", e)
        return None


def save_memory(chat_id, memory):
    if not memory:
        return
    ref = db.collection("users").document(str(chat_id))
    if memory["type"] == "profile":
        ref.set({memory["key"]: memory["value"]}, merge=True)
    else:
        ref.set({memory["type"] + "s": firestore.ArrayUnion([memory["value"]])}, merge=True)


# ================= GPT PARSER =================
def gpt_parse(chat_id, text):
    profile = get_user_profile(chat_id)
    profile_text = f"""
Информация о пользователе:
Имя: {profile.get('name','неизвестно')}
Предпочтения: {profile.get('style','обычно')}
Основной фокус: {profile.get('main_focus','разное')}
"""

    history = get_chat_history(chat_id, limit=10)

    messages = [
        {"role": "system", "content": NODDY_SYSTEM_PROMPT},
        {"role": "system", "content": profile_text},
        *history,
        {"role": "user", "content": text}
    ]

    today = date.today().isoformat()
    prompt = f"""
Сегодня: {today}

Определи намерение пользователя и верни JSON строго такого формата:
{{
  "intent": "create|view|chat",
  "entity": "event|task|note|null",
  "view_date": "YYYY-MM-DD|null",
  "view_range_days": number|null,
  "title": string|null,
  "content": string|null,
  "date": "YYYY-MM-DD|null",
  "time": "HH:MM|null",
  "duration_minutes": number|null
}}

intent=create только если есть явное слово:
- создай, добавь, запиши, поставь, внеси

intent=view — для просмотра событий и задач
intent=chat — для обычного общения
"""

    try:
        r = openai_client.chat.completions.create(
            model="gpt-4o-mini",
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": prompt}, {"role": "user", "content": text}],
            temperature=0
        )

        content = r.choices[0].message.content


        if isinstance(content, str):
            try:
                data = json.loads(content)
            except Exception as e:
                print("JSON parse error:", e, content)
                data = {"intent": "chat", "entity": None}
        elif isinstance(content, dict):
            data = content
        else:
            data = {"intent": "chat", "entity": None}

        if data.get("intent") == "create":
            if not data.get("time"):
                data["time"] = "09:00"
            if not data.get("duration_minutes"):
                data["duration_minutes"] = 60

        if not data.get("entity"):
            data["entity"] = None

        return data

    except Exception as e:
        print("GPT error:", e)
        return {"intent": "chat", "entity": None}

# ================= SMART INPUT & GOOGLE CODE =================
@bot.message_handler(func=lambda m: True)
def universal_handler(message):
    chat_id = message.chat.id
    text = message.text
    if not text:
        return

    if chat_id in global_flows:
        flow = global_flows[chat_id]
        try:
            flow.fetch_token(code=text)
            creds = flow.credentials
            db.collection("users").document(str(chat_id)).set(
                {"google_tokens": json.loads(creds.to_json())},
                merge=True
            )
            bot.send_message(chat_id, "✅ Google аккаунт успешно подключён!")
            del global_flows[chat_id]
        except Exception as e:
            bot.send_message(chat_id, f"❌ Ошибка авторизации: {e}")
        return

    if message.chat.type in ["group", "supergroup"]:
        bot_username = bot.get_me().username.lower()
        if bot_username not in text.lower() and "нодди" not in text.lower():
            return

    parsed = gpt_parse(chat_id, text)
    if not parsed or not isinstance(parsed, dict):
        parsed = {"intent": "chat"}

    intent = parsed.get("intent", "chat")
    entity = parsed.get("entity")

    if intent == "chat":
        mode = detect_mode(text)
        if mode in ["event", "task"]:
            intent = "view"
            entity = mode
            if "сегодня" in text.lower():
                parsed["view_range_days"] = 1
            elif "неделя" in text.lower():
                parsed["view_range_days"] = 7
            else:
                parsed["view_range_days"] = 7

    if intent == "view":
        if entity == "event":
            if parsed.get("view_date"):
                show_calendar_for_date(chat_id, parsed["view_date"])
            else:
                days = parsed.get("view_range_days") or 7
                show_calendar(chat_id, days)
            return

        if entity == "task":
            show_tasks(chat_id)
            return

    if intent == "create":
        set_pending(chat_id, parsed)
        if entity == "event":
            create_event_preview(chat_id, parsed)
            return
        if entity == "task":
            create_task_preview(chat_id, parsed)
            return
        if entity == "note":
            create_note_preview(chat_id, parsed)
            return

    reply_with_chatgpt(chat_id, text)
# ================= NODDY CHECK =================
def detect_mode(text: str) -> str | None:

    text_lower = text.lower()

    event_keywords = ["событие", "события", "календарь", "мероприятие", "встреча"]
    if any(word in text_lower for word in event_keywords):
        return "event"

    task_keywords = ["задача", "задачи", "дело", "напоминание", "todo"]
    if any(word in text_lower for word in task_keywords):
        return "task"
    
    return None

def needs_verification(text: str) -> bool:
    return any(w in text.lower() for w in [
        "факт", "исследован", "доказано", "точно", "лучший",
        "самый", "гарантированно", "статистика"
    ])

def verify_answer(user_text: str, answer: str) -> str:

    prompt = f"""
Ты — проверяющий ассистент.
Проверь ответ на корректность и достоверность.

Пользователь спросил:
{user_text}

Ответ ассистента:
{answer}

Правила:
- если всё корректно → верни ТОТ ЖЕ текст
- если есть ошибки, выдумки или чрезмерная уверенность → исправь
- не добавляй новой информации
- стиль дружелюбный, краткий
"""

    try:
        r = openai_client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": prompt}
            ],
            temperature=0
        )
        return r.choices[0].message.content.strip()
    except Exception as e:
        print("VERIFY ERROR:", e)
        return answer

# ================= REPLY GPT =================
def reply_with_chatgpt(chat_id, text):
    stop_event = threading.Event()
    threading.Thread(
        target=show_typing,
        args=(chat_id, stop_event),
        daemon=True
    ).start()
    history = get_chat_history(chat_id)
    pending = get_pending(chat_id)
    profile_context = build_user_profile_context(chat_id)
    messages = [
        {"role": "system", "content": NODDY_SYSTEM_PROMPT},
        {"role": "system", "content": profile_context},
        {"role": "system", "content": f"Текущий незавершённый сценарий: {json.dumps(pending, ensure_ascii=False)}" if pending else ""},
        *history,
        {"role": "user", "content": text}
    ]
    try:
        r = openai_client.chat.completions.create(
            model="gpt-4o-mini",
            messages=messages,
            temperature=0.7
        )
        draft = r.choices[0].message.content

        checked = verify_answer(text, draft) if needs_verification(draft) else draft

        bot.send_message(chat_id, checked)
        save_chat_history(chat_id, "assistant", checked)
    except Exception as e:
        bot.send_message(chat_id, f"❌ Ошибка при ответе: {e}")
        print("GPT ERROR:", e)
    finally:
        stop_event.set()

#================= EVENT CREATION =================
def create_event_preview(chat_id: int, data: dict):

    stop_event = threading.Event()
    threading.Thread(target=show_typing, args=(chat_id, stop_event), daemon=True).start()

    try:
        pending = get_pending(chat_id)
        if pending:
            for key in ["date", "time", "duration_minutes", "title", "entity"]:
                if not data.get(key) and pending.get(key):
                    data[key] = pending[key]

        if not data.get("date"):
            bot.send_message(chat_id, "❌ Не указана дата события. Уточните, пожалуйста.")
            return
        if not data.get("time"):
            data["time"] = "09:00"
        if not data.get("duration_minutes"):
            data["duration_minutes"] = 60

        tz_str = get_user_timezone(chat_id)
        tz = ZoneInfo(tz_str)

        start_dt = datetime.fromisoformat(f"{data['date']}T{data['time']}").replace(tzinfo=tz)
        end_dt = start_dt + timedelta(minutes=data["duration_minutes"])

        set_pending(chat_id, data)

        h, m = divmod(data["duration_minutes"], 60)
        dur_str = f"{h} ч {m} мин" if h and m else f"{h} ч" if h else f"{m} мин"

        text = (
            f"📅 <b>{data.get('title','Без названия')}</b>\n\n"
            f"🕒 {start_dt.strftime('%d.%m.%Y • %H:%M')} – {end_dt.strftime('%H:%M')}\n"
            f"⏱ {dur_str}"
        )

        kb = InlineKeyboardMarkup(row_width=2)
        kb.add(
            InlineKeyboardButton("✅ Создать", callback_data="confirm"),
            InlineKeyboardButton("❌ Отмена", callback_data="cancel")
        )

        bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=kb)

    except Exception as e:
        bot.send_message(chat_id, "❌ Не удалось подготовить событие")
        print("CREATE EVENT PREVIEW ERROR:", e)
    finally:
        stop_event.set()

def insert_event_to_calendar(chat_id: int, data: dict):

    pending = get_pending(chat_id)
    if pending:
        for key in ["date", "time", "duration_minutes", "title"]:
            if not data.get(key) and pending.get(key):
                data[key] = pending[key]

    if not data.get("date") or not data.get("time"):
        return "❌ Не указаны дата или время события"

    calendar = get_calendar(chat_id)
    if not calendar:
        return "❌ Календарь не подключён"

    tz_str = get_user_timezone(chat_id)
    tz = ZoneInfo(tz_str)

    start_dt = datetime.fromisoformat(f"{data['date']}T{data['time']}").replace(tzinfo=tz)
    duration = data.get("duration_minutes", 60)
    end_dt = start_dt + timedelta(minutes=duration)

    event_body = {
        "summary": data.get("title", "Без названия"),
        "start": {"dateTime": start_dt.isoformat(), "timeZone": tz_str},
        "end": {"dateTime": end_dt.isoformat(), "timeZone": tz_str},
    }

    try:
        calendar.events().insert(calendarId="primary", body=event_body).execute()

        h, m = divmod(duration, 60)
        dur_str = f"{h} ч {m} мин" if h and m else f"{h} ч" if h else f"{m} мин"
        text = (
            f"✅ Событие создано:\n\n"
            f"📅 <b>{data.get('title', 'Без названия')}</b>\n"
            f"🕒 {start_dt.strftime('%d.%m.%Y • %H:%M')} – {end_dt.strftime('%H:%M')}\n"
            f"⏱ {dur_str}"
        )

        set_pending(chat_id, {})

        return text

    except Exception as e:
        print("INSERT EVENT ERROR:", e)
        return f"❌ Ошибка при создании события: {e}"
    
# ================= SHOW CALENDAR =================
def show_calendar(chat_id: int, days: int = 7):
    calendar = get_calendar(chat_id)
    if not calendar:
        bot.send_message(chat_id, "❌ Календарь не подключён")
        return

    now = datetime.now().astimezone()
    time_min = now.isoformat()
    time_max = (now + timedelta(days=days)).isoformat()

    try:
        result = calendar.events().list(
            calendarId="primary",
            timeMin=time_min,
            timeMax=time_max,
            singleEvents=True,
            orderBy="startTime"
        ).execute()
    except Exception as e:
        bot.send_message(chat_id, "❌ Ошибка получения событий")
        print(e)
        return

    events = result.get("items", [])

    if not events:
        bot.send_message(
            chat_id,
            "📭 <b>Событий на этот период нет</b>",
            parse_mode="HTML"
        )
        return

    bot.send_message(
        chat_id,
        f"📆 <b>События на ближайшие {days} дней</b>",
        parse_mode="HTML"
    )

    for e in events:
        start_raw = e.get("start", {}).get("dateTime")

        if not start_raw:
            continue

        try:
            start_dt = datetime.fromisoformat(start_raw)
        except Exception:
            continue

        title = e.get("summary", "Без названия")

        text = (
            f"📌 <b>{title}</b>\n"
            f"🕒 {start_dt.strftime('%d.%m.%Y • %H:%M')}"
        )

        bot.send_message(
            chat_id,
            text,
            parse_mode="HTML",
            reply_markup=event_actions_kb(e["id"])
        )


def show_calendar_for_date(chat_id, date_str):
    calendar = get_calendar(chat_id)
    if not calendar:
        bot.send_message(chat_id, "❌ Не удалось подключиться к Google Calendar")
        return

    tz = get_user_timezone(chat_id)
    start = datetime.fromisoformat(date_str).replace(tzinfo=ZoneInfo(tz))
    end = start + timedelta(days=1)

    events = calendar.events().list(
        calendarId="primary",
        timeMin=start.isoformat(),
        timeMax=end.isoformat(),
        singleEvents=True,
        orderBy="startTime"
    ).execute().get("items", [])

    if not events:
        bot.send_message(
            chat_id,
            f"📅 {start.strftime('%d %B')}\n\nНа этот день событий нет 😌"
        )
        return

    bot.send_message(chat_id, f"📅 {start.strftime('%d %B')}")

    for e in events:
        start_raw = e.get("start", {}).get("dateTime")
        end_raw = e.get("end", {}).get("dateTime")
        if not start_raw or not end_raw:
            continue

        try:
            start_dt = datetime.fromisoformat(start_raw).astimezone(ZoneInfo(tz))
            end_dt = datetime.fromisoformat(end_raw).astimezone(ZoneInfo(tz))
        except Exception:
            continue

        title = e.get("summary", "Без названия")
        time_str = f"{start_dt.strftime('%H:%M')}–{end_dt.strftime('%H:%M')}"

        text = f"🕒 {time_str}\n📌 {title}"

        bot.send_message(
            chat_id,
            text,
            reply_markup=event_actions_kb(e["id"])
        )

# ================= SHOW TASKS =================
def create_task_preview(chat_id: int, data: dict):
    content = data.get("content") or data.get("title")

    if not content:
        bot.send_message(chat_id, "❌ Не указано описание задачи")
        return

    set_pending(chat_id, data)

    text = f"☑️ <b>Задача</b>\n\n{content}"

    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("✅ Создать", callback_data="confirm"),
        InlineKeyboardButton("❌ Отмена", callback_data="cancel")
    )

    bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=kb)

def show_tasks(chat_id):
    service = get_tasks(chat_id)
    if not service:
        bot.send_message(chat_id, "❌ Google Tasks не подключён")
        return

    try:
        tasklists = service.tasklists().list().execute().get("items", [])
        if not tasklists:
            bot.send_message(chat_id, "📋 Списков задач нет")
            return

        default_tasklist = tasklists[0]["id"]
        tasks_result = service.tasks().list(tasklist=default_tasklist).execute()
        tasks = tasks_result.get('items', [])
        tasks = [t for t in tasks if t.get('status') == 'needsAction']

        if not tasks:
            bot.send_message(chat_id, "📋 У тебя пока нет активных задач.")
            return

        mapping_ref = db.collection("task_mapping").document(str(chat_id))
        mapping_data = {t['id']: default_tasklist for t in tasks}
        mapping_ref.set(mapping_data, merge=True)

        for t in tasks:
            title = t.get('title', 'Без названия')
            task_id = t.get('id')

            kb = InlineKeyboardMarkup()
            kb.add(InlineKeyboardButton("🗑️ Удалить", callback_data=f"task_del:{task_id}"))

            bot.send_message(chat_id, f"📌 {title}", reply_markup=kb)

    except Exception as e:
        print("Ошибка при получении задач:", e)
        bot.send_message(chat_id, "❌ Не удалось получить задачи.")

@bot.callback_query_handler(func=lambda call: call.data.startswith(("task_done:", "task_del:")))
def handle_task_buttons(call):
    chat_id = call.message.chat.id
    service = get_tasks(chat_id)
    if not service:
        bot.answer_callback_query(call.id, "❌ Google Tasks не подключён")
        return

    action, task_id = call.data.split(":")

    mapping_doc = db.collection("task_mapping").document(str(chat_id)).get()
    tasklist_id = mapping_doc.to_dict().get(task_id)
    if not tasklist_id:
        bot.answer_callback_query(call.id, "❌ Не удалось найти задачу")
        return

    try:
        if action == "task_del":
            service.tasks().delete(
                tasklist=tasklist_id,
                task=task_id
            ).execute()

            bot.edit_message_text(
                "🗑 Задача удалена",
                chat_id=chat_id,
                message_id=call.message.message_id
            )
            bot.answer_callback_query(call.id, "🗑 Задача удалена")

    except Exception as e:
        print("Ошибка при обработке кнопки задачи:", e)
        bot.answer_callback_query(call.id, "❌ Не удалось выполнить действие")


# ================= FORMAT EVENT TIME =================
def format_event_time(event, tz):
    start_raw = event["start"].get("dateTime")
    end_raw = event["end"].get("dateTime")

    if not start_raw or not end_raw:
        return None, None, None

    start = datetime.fromisoformat(start_raw).astimezone(ZoneInfo(tz))
    end = datetime.fromisoformat(end_raw).astimezone(ZoneInfo(tz))

    date_str = start.strftime("%Y-%m-%d")
    time_str = f"{start.strftime('%H:%M')}–{end.strftime('%H:%M')}"

    return date_str, time_str, start

# ================= FORMAT =====================
def header(title):
    return f"{title}\n\n"

def block(*lines):
    return "\n".join(lines) + "\n\n"

def soft(text):
    return f"{text}"

def event_actions_kb(event_id):
    kb = InlineKeyboardMarkup()
    kb.add(
        InlineKeyboardButton("⏰ Напомнить", callback_data=f"event_remind:{event_id}"),
        InlineKeyboardButton("🗑 Удалить", callback_data=f"event_del:{event_id}")
    )
    return kb

  
# ================= SAVE NOTES =================
def create_note_preview(chat_id: int, data: dict):
    title = data.get("title")

    if not title:
        bot.send_message(chat_id, "❌ Пустая заметка")
        return

    set_pending(chat_id, data)

    text = f"📝 <b>Заметка</b>\n\n{title}"

    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("✅ Сохранить", callback_data="confirm"),
        InlineKeyboardButton("❌ Отмена", callback_data="cancel")
    )

    bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=kb)

def save_note(chat_id, text):
    stop_event = threading.Event()
    threading.Thread(target=show_typing, args=(chat_id, stop_event), daemon=True).start()
    try:
        docs = get_docs(chat_id)
        if not docs:
            raise Exception("Google Docs недоступен")

        doc = docs.documents().create(
            body={"title": "Заметка от бота"}
        ).execute()

        doc_id = doc["documentId"]

        docs.documents().batchUpdate(
            documentId=doc_id,
            body={
                "requests": [
                    {
                        "insertText": {
                            "location": {"index": 1},
                            "text": text
                        }
                    }
                ]
            }
        ).execute()
    finally:
        stop_event.set()

# ================= COMMANDS =================
@bot.message_handler(commands=["start"])
def start(message):
    bot.send_message(
        message.chat.id,
        "🤖 Ассистент запущен\n\n"
        "/today — сегодня\n"
        "/week — неделя\n"
        "/timezone Europe/Moscow"
    )

@bot.message_handler(commands=["timezone"])
def timezone_cmd(message):
    parts = message.text.split()
    if len(parts) != 2:
        bot.send_message(message.chat.id, "Пример: /timezone Europe/Moscow")
        return
    try:
        ZoneInfo(parts[1])
        set_user_timezone(message.chat.id, parts[1])
        bot.send_message(message.chat.id, f"✅ Таймзона: {parts[1]}")
    except Exception:
        bot.send_message(message.chat.id, "❌ Неверная таймзона")

@bot.message_handler(commands=["today"])
def today_menu(message):
    kb = InlineKeyboardMarkup()
    kb.add(
        InlineKeyboardButton("📆 События", callback_data="today_event"),
        InlineKeyboardButton("☑️ Задачи", callback_data="today_task")
    )
    bot.send_message(message.chat.id, "📅 Что показать на сегодня?", reply_markup=kb)

@bot.message_handler(commands=["week"])
def week_menu(message):
    kb = InlineKeyboardMarkup()
    kb.add(
        InlineKeyboardButton("📆 События", callback_data="week_event"),
        InlineKeyboardButton("☑️ Задачи", callback_data="week_task")
    )
    bot.send_message(message.chat.id, "📆 Что показать на неделю?", reply_markup=kb)

# ================= CALLBACKS =================
@bot.callback_query_handler(func=lambda c: c.data.startswith("event_remind:"))
def remind_event_callback(call):
    chat_id = call.message.chat.id
    event_id = call.data.split(":")[1]

    calendar = get_calendar(chat_id)
    if not calendar:
        bot.answer_callback_query(call.id, "❌ Calendar недоступен")
        return

    event = calendar.events().get(calendarId="primary", eventId=event_id).execute()
    title = event.get("summary", "Событие")
    start_raw = event["start"].get("dateTime")

    if not start_raw:
        bot.answer_callback_query(call.id, "❌ Нет времени события")
        return

    start_dt = datetime.fromisoformat(start_raw)
    notify_at = start_dt - timedelta(minutes=30)

    db.collection("reminders").add({
        "chat_id": str(chat_id),
        "event_id": event_id,
        "title": title,
        "start_at": start_dt.astimezone(ZoneInfo("UTC")).isoformat(),
        "notify_at": notify_at.astimezone(ZoneInfo("UTC")).isoformat(),
        "sent": False
    })

    bot.answer_callback_query(call.id, "⏰ Напоминание установлено")
    bot.send_message(
        chat_id,
        f"⏰ Напомню за 30 минут\n\n📌 {title}\n🕒 {start_dt.strftime('%H:%M')}"
    )

@bot.callback_query_handler(func=lambda c: c.data in ["confirm", "cancel"])
def confirm_cancel_callback(call):
    chat_id = call.message.chat.id
    pending = get_pending(chat_id)

    if not pending:
        bot.answer_callback_query(call.id, "Данные устарели")
        return

    if call.data == "cancel":
        bot.edit_message_text(
            f"❌ Действие отменено: {pending.get('title','—')}",
            chat_id=chat_id,
            message_id=call.message.message_id
        )
        set_pending(chat_id, {})
        bot.answer_callback_query(call.id, "❌ Отменено")
        return

    entity = pending.get("entity")

    if entity == "event":
        text = insert_event_to_calendar(chat_id, pending)

        bot.edit_message_text(
            text,
            chat_id=chat_id,
            message_id=call.message.message_id,
            parse_mode="HTML"
        )

        set_pending(chat_id, {})
        bot.answer_callback_query(call.id, "✅ Событие создано")
        return

    if entity == "task":
        try:
            tasks_api = get_tasks(chat_id)
            if not tasks_api:
                raise Exception("Google Tasks не подключён")

            tasklists = tasks_api.tasklists().list().execute().get("items", [])
            if not tasklists:
                raise Exception("Нет списка задач")

            tasks_api.tasks().insert(
                tasklist=tasklists[0]["id"],
                body={"title": pending.get("title")}
            ).execute()

            bot.edit_message_text(
                f"☑️ Задача создана:\n\n{pending.get('title')}",
                chat_id=chat_id,
                message_id=call.message.message_id
            )

            set_pending(chat_id, {})
            bot.answer_callback_query(call.id, "✅ Задача создана")

        except Exception as e:
            bot.answer_callback_query(call.id, f"Ошибка: {e}")
        return

    if entity == "note":
        try:
            save_note(chat_id, pending.get("title"))

            bot.edit_message_text(
                f"📝 Заметка сохранена:\n\n{pending.get('title')}",
                chat_id=chat_id,
                message_id=call.message.message_id
            )

            set_pending(chat_id, {})
            bot.answer_callback_query(call.id, "✅ Заметка сохранена")

        except Exception as e:
            bot.answer_callback_query(call.id, f"Ошибка: {e}")
        return

    bot.answer_callback_query(call.id, "❌ Неизвестный тип действия")


@bot.callback_query_handler(func=lambda c: c.data.startswith(("task_done:", "task_del:", "event_del:")))
def action_callback(call):
    chat_id = call.message.chat.id
    data = call.data

    try:
        if data.startswith("task_done:"):
            task_id, tasklist_id = data.split(":")[1].split("|")
            tasks = get_tasks(chat_id)
            tasks.tasks().patch(
                tasklist=tasklist_id,
                task=task_id,
                body={"status": "completed"}
            ).execute()
            bot.edit_message_text("✅ Задача выполнена", chat_id, call.message.message_id)

        elif data.startswith("task_del:"):
            task_id, tasklist_id = data.split(":")[1].split("|")
            tasks = get_tasks(chat_id)
            tasks.tasks().delete(
                tasklist=tasklist_id,
                task=task_id
            ).execute()
            bot.edit_message_text("🗑 Задача удалена", chat_id, call.message.message_id)

        elif data.startswith("event_del:"):
            event_id = data.split(":")[1]
            calendar = get_calendar(chat_id)
            calendar.events().delete(
                calendarId="primary",
                eventId=event_id
            ).execute()
            bot.edit_message_text("🗑 Событие удалено", chat_id, call.message.message_id)

        bot.answer_callback_query(call.id, "Готово")

    except Exception as e:
        bot.answer_callback_query(call.id, f"Ошибка: {e}")


@bot.message_handler(content_types=["voice"])
def handle_voice(message):
    chat_id = message.chat.id
    file_info = bot.get_file(message.voice.file_id)
    file_path = file_info.file_path

    downloaded_file = bot.download_file(file_path)

    temp_dir = tempfile.gettempdir()
    audio_filename = os.path.join(temp_dir, f"{message.voice.file_id}.ogg")

    with open(audio_filename, "wb") as f:
        f.write(downloaded_file)

    try:
        with open(audio_filename, "rb") as audio_file:
            r = openai_client.audio.transcriptions.create(
                model="whisper-1",
                file=audio_file
            )
        text = r.text


        universal_handler(type("Message", (), {"chat": message.chat, "text": text}))
    except Exception as e:
        bot.send_message(chat_id, f"❌ Ошибка распознавания голоса: {e}")
        print("VOICE ERROR:", e)
    finally:
        if os.path.exists(audio_filename):
            os.remove(audio_filename)

# =================TIMEZONE =================
@bot.message_handler(commands=["timezone"])
def timezone_cmd(message):
    parts = message.text.split()
    if len(parts) != 2:
        bot.send_message(message.chat.id, "Пример: /timezone Europe/Moscow")
        return
    try:
        ZoneInfo(parts[1])
        set_user_timezone(message.chat.id, parts[1])
        bot.send_message(message.chat.id, f"✅ Таймзона: {parts[1]}")
    except Exception:
        bot.send_message(message.chat.id, "❌ Неверная таймзона")


# ================= START REMINDER WORKER =================
def reminder_worker():
    while True:
        now_utc = datetime.now(tz=ZoneInfo("UTC"))
        reminders = db.collection("reminders").where(
            filter=FieldFilter("sent", "==", False)
        ).stream()

        for r in reminders:
            data = r.to_dict()
            chat_id = int(data["chat_id"])
            title = data.get("title", "Событие")
            try:
                notify_at = datetime.fromisoformat(data["notify_at"])
                if notify_at.tzinfo is None:
                    notify_at = notify_at.replace(tzinfo=ZoneInfo("UTC"))

                if notify_at <= now_utc:
                    bot.send_message(
                        chat_id,
                        f"⏰ Напоминание\n\n📌 {title}\n🕒 Через 30 минут"
                    )
                    r.reference.update({"sent": True})
            except Exception as e:
                print("Reminder error:", e)
        time.sleep(30)

threading.Thread(target=reminder_worker, daemon=True).start()

# ================= RUN BOT =================
print("🤖 Bot started")
bot.polling(none_stop=True, skip_pending=True)