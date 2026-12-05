from datetime import datetime
import json
import os
import re
from threading import Thread
from flask import Flask
import telebot
from telebot import types

# --- SOZLAMALAR ---
BOT_TOKEN = os.environ.get("BOT_TOKEN", "9022433568:AAEqMm4fXCQ0iI7V6P1VsVVY9Yog83Dvzfg")
ADMIN_ID = int(os.environ.get("ADMIN_ID", "8014418451"))
BASE_CHANNEL_ID = int(os.environ.get("BASE_CHANNEL_ID", "-1005653953468"))
DB_FILE = "movies.json"

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")

# Taklif va reklama yozish holatini saqlash uchun
waiting_for_admin_msg = set()


# --- UPTIMEROBOT UCHUN MINI WEB SERVER ---
app = Flask(__name__)


@app.route("/")
@app.route("/ping")
def home():
    return "Infinity Kino Bot is running!", 200


def run_web():
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)


# --- SANA VA BAZA ---
def today_str():
    return datetime.now().strftime("%Y-%m-%d")


def month_str():
    return datetime.now().strftime("%Y-%m")


def load_db():
    default_db = {
        "last_code": 0,
        "movies": {},
        "users": [],
        "blocked_users": [],
        "daily_active": {},
        "monthly_active": {}
    }
    if not os.path.exists(DB_FILE):
        return default_db

    with open(DB_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)

    for key, val in default_db.items():
        if key not in data:
            data[key] = val
    return data


def save_db(data):
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=4)


def track_activity(user_id, is_start=False):
    db = load_db()
    t_key = today_str()
    m_key = month_str()

    if is_start and user_id not in db["users"]:
        db["users"].append(user_id)

    if user_id in db["blocked_users"]:
        db["blocked_users"].remove(user_id)

    db["daily_active"].setdefault(t_key, [])
    if user_id not in db["daily_active"][t_key]:
        db["daily_active"][t_key].append(user_id)

    db["monthly_active"].setdefault(m_key, [])
    if user_id not in db["monthly_active"][m_key]:
        db["monthly_active"][m_key].append(user_id)

    save_db(db)


def mark_blocked_if_needed(user_id, error):
    err_text = str(error).lower()
    if "bot was blocked by the user" in err_text or "user is deactivated" in err_text:
        db = load_db()
        if user_id not in db["blocked_users"]:
            db["blocked_users"].append(user_id)
            save_db(db)
        return True
    return False


# --- TAVSIFNI AJARATISH VA BIR XIL SHABLONGA SOLISH ---
def extract_field(text, labels):
    for label in labels:
        pattern = rf"(?:^|\n)\s*(?:[^\w\s]*\s*)?{re.escape(label)}\s*[:\-–—]\s*(.+)"
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            val = match.group(1).strip()
            # Agar qiymat "yo'q", "noma'lum", "-" kabi bo'lsa, bo'sh deb hisoblaymiz
            if val.lower() in {"yo'q", "yoq", "noma'lum", "nomalum", "none", "null", "-", "—", ""}:
                return ""
            return val
    return ""


def parse_movie_data(raw_caption, fallback_code):
    text = (raw_caption or "").strip()

    nomi = extract_field(text, ["nomi", "kino nomi", "name", "title"])
    if not nomi:
        # Agar "Nomi:" yozilmagan bo'lsa, birinchi mazmunli qatorni olamiz
        for line in text.splitlines():
            clean_line = re.sub(r"^[^\w\u0400-\u04FF]+", "", line).strip()
            if not clean_line:
                continue
            if re.match(r"^(prem\w*|kod\w*|yil\w*|sifat\w*|reyting\w*|imdb|davlat\w*|til\w*|janr\w*|davomiylik\w*)", clean_line, re.IGNORECASE):
                continue
            if len(clean_line) >= 2:
                nomi = clean_line
                break

    yili = extract_field(text, ["yili", "yil", "chiqarilgan yili", "year"])
    # Yildan faqat 4 xonali sonni ajratishga urinamiz
    if yili:
        yr_match = re.search(r"\b(19\d{2}|20\d{2})\b", yili)
        yili = yr_match.group(1) if yr_match else yili

    sifati = extract_field(text, ["sifati", "sifat", "format", "quality"])
    reyting = extract_field(text, ["reyting", "imdb", "rating"])
    davlati = extract_field(text, ["davlati", "davlat", "mamlakat", "country"])
    tili = extract_field(text, ["tili", "til", "ovoz", "language"])
    janri = extract_field(text, ["janri", "janr", "genre"])

    if not tili:
        if "rus" in text.lower():
            tili = "Rus tilida"
        elif "ingliz" in text.lower() or "english" in text.lower():
            tili = "Ingliz tilida"
        else:
            tili = "O’zbek tilida"

    return {
        "nomi": nomi or f"Kino #{fallback_code}",
        "yili": yili,
        "sifati": sifati,
        "reyting": reyting,
        "davlati": davlati,
        "tili": tili,
        "janri": janri
    }


def format_movie_caption(data, code=None):
    lines = [f"🎬 Nomi: {data.get('nomi', '')}"]

    if data.get("yili"):
        lines.append(f"🗓️ Yili: {data['yili']}")

    if data.get("sifati"):
        lines.append(f"📹 Sifati: {data['sifati']}")

    if data.get("reyting"):
        reyting_val = data["reyting"]
        if "imdb" not in reyting_val.lower():
            lines.append(f"⭐️ Reyting: IMDb — {reyting_val}")
        else:
            lines.append(f"⭐️ Reyting: {reyting_val}")

    if data.get("davlati"):
        lines.append(f"🌍 Davlati:  {data['davlati']}")

    if data.get("tili"):
        lines.append(f"🇺🇿 Tili: {data['tili']}")

    if data.get("janri"):
        lines.append(f"🎭 Janri: {data['janri']}")

    lines.append("----------------------")
    if code is not None:
        lines.append(f"🔢 Kino kodi: <code>{code}</code>")

    return "\n".join(lines)


def main_menu_keyboard():
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True)
    kb.add(types.KeyboardButton("✉️ Taklif va reklama"))
    return kb


# --- 1. YOPQ KANALGA VIDEO TASHLANGANDA AVTOMATIK KOD BERISH ---
@bot.channel_post_handler(func=lambda m: m.chat.id == BASE_CHANNEL_ID, content_types=["video"])
def auto_add_movie(message):
    db = load_db()
    new_code = db["last_code"] + 1
    code_str = str(new_code)

    parsed = parse_movie_data(message.caption, code_str)

    db["last_code"] = new_code
    db["movies"][code_str] = {
        "message_id": message.message_id,
        "data": parsed,
        "caption": format_movie_caption(parsed),
        "views": 0
    }
    save_db(db)

    bot_username = bot.get_me().username
    deep_link = f"https://t.me/{bot_username}?start={code_str}"

    try:
        bot.send_message(
            chat_id=ADMIN_ID,
            text=(
                f"✅ <b>Yangi kino bazaga qo‘shildi!</b>\n\n"
                f"🔢 <b>Kodi:</b> <code>{code_str}</code>\n"
                f"🎬 <b>Nomi:</b> {parsed['nomi']}\n"
                f"🔗 <b>Tezkor havola:</b> {deep_link}"
            )
        )
    except Exception as e:
        print(f"Adminga xabar yuborishda xato: {e}")


def send_movie_by_code(user_id, chat_id, code):
    db = load_db()
    movie = db["movies"].get(code)

    if not movie:
        bot.send_message(chat_id, "❌ Bunday kodli kino topilmadi. Kodni tekshirib qayta yuboring.")
        return

    try:
        if "data" in movie and isinstance(movie["data"], dict):
            final_caption = format_movie_caption(movie["data"], code=code)
        else:
            parsed = parse_movie_data(movie.get("caption", ""), code)
            final_caption = format_movie_caption(parsed, code=code)

        bot.copy_message(
            chat_id=chat_id,
            from_chat_id=BASE_CHANNEL_ID,
            message_id=movie["message_id"],
            caption=final_caption
        )
        movie["views"] += 1
        save_db(db)
    except Exception as e:
        blocked = mark_blocked_if_needed(user_id, e)
        if not blocked:
            bot.send_message(chat_id, "⚠️ Kinoni yuborishda xatolik yuz berdi.")
        print(f"Xatolik: {e}")


def search_movies_by_name(chat_id, query):
    db = load_db()
    q_low = query.lower().strip()
    matches = []

    for code, info in db["movies"].items():
        data = info.get("data") or parse_movie_data(info.get("caption", ""), code)
        haystack = f"{data.get('nomi', '')} {data.get('janri', '')} {data.get('yili', '')}".lower()
        if q_low in haystack:
            matches.append((code, data.get("nomi", f"Kino #{code}")))

    if not matches:
        bot.send_message(
            chat_id,
            f"😔 <b>«{query}»</b> bo‘yicha kino topilmadi.\n"
            "Boshqa nom bilan urinib ko‘ring yoki raqamli <b>kod</b> yuboring."
        )
        return

    lines = [f"🔎 <b>«{query}» bo‘yicha topilgan kinolar:</b>\n"]
    for code, title in matches[:15]:
        lines.append(f"🎬 {title} — kod: <code>{code}</code>")

    lines.append("\n💡 Kinoni olish uchun uning <b>kodini</b> yuboring.")
    bot.send_message(chat_id, "\n".join(lines))


# --- 2. /START VA DEEP LINK ---
@bot.message_handler(commands=["start"])
def cmd_start(message):
    user_id = message.from_user.id
    waiting_for_admin_msg.discard(user_id)
    track_activity(user_id, is_start=True)

    parts = message.text.split(maxsplit=1)
    if len(parts) == 2 and parts[1].strip().isdigit():
        send_movie_by_code(user_id, message.chat.id, parts[1].strip())
        return

    bot.send_message(
        message.chat.id,
        f"👋 Assalomu alaykum, <b>{message.from_user.first_name}</b>!\n\n"
        "🎬 Kino olish uchun <b>kodini</b> yuboring (masalan: <code>1</code>)\n"
        "🔎 Yoki kino <b>nomini</b> yozib qidiring.",
        reply_markup=main_menu_keyboard()
    )


# --- 3. ADMIN STATISTIKASI ---
@bot.message_handler(commands=["stat"], func=lambda m: m.from_user.id == ADMIN_ID)
def cmd_stat(message):
    db = load_db()
    t_key = today_str()
    m_key = month_str()

    total_starts = len(db["users"])
    blocked_count = len(db["blocked_users"])
    today_count = len(db["daily_active"].get(t_key, []))
    month_count = len(db["monthly_active"].get(m_key, []))
    movies_count = len(db["movies"])

    bot.send_message(
        message.chat.id,
        "📊 <b>Bot statistikasi:</b>\n\n"
        f"▶️ Start bosganlar (jami): <b>{total_starts} ta</b>\n"
        f"🚫 Bloklaganlar: <b>{blocked_count} ta</b>\n"
        f"📅 Bugun kirganlar ({t_key}): <b>{today_count} ta</b>\n"
        f"🗓 Bu oy kirganlar ({m_key}): <b>{month_count} ta</b>\n"
        f"🎬 Kinolar soni: <b>{movies_count} ta</b>"
    )


# --- 4. TAKLIF VA REKLAMA TUGMASI ---
@bot.message_handler(func=lambda m: m.text == "✉️ Taklif va reklama")
def ask_ad_or_suggestion(message):
    user_id = message.from_user.id
    track_activity(user_id, is_start=False)
    waiting_for_admin_msg.add(user_id)

    bot.send_message(
        message.chat.id,
        "✉️ <b>Taklif yoki reklama</b> bo‘yicha murojaatingizni yozib yuboring.\n"
        "Bekor qilish uchun /cancel yuboring.",
        reply_markup=main_menu_keyboard()
    )


@bot.message_handler(commands=["cancel"])
def cancel_action(message):
    user_id = message.from_user.id
    if user_id in waiting_for_admin_msg:
        waiting_for_admin_msg.remove(user_id)
        bot.send_message(message.chat.id, "❌ Murojaat yuborish bekor qilindi.", reply_markup=main_menu_keyboard())


# --- 5. MATNLI XABARLAR (MUROJAAT, KOD YOKI NOM) ---
@bot.message_handler(content_types=["text"])
def handle_text(message):
    user_id = message.from_user.id
    track_activity(user_id, is_start=False)
    text = message.text.strip()

    # Agar foydalanuvchi taklif/reklama yozish rejimida bo'lsa
    if user_id in waiting_for_admin_msg:
        waiting_for_admin_msg.remove(user_id)
        username_part = f"@{message.from_user.username}" if message.from_user.username else "yo‘q"

        try:
            bot.send_message(
                ADMIN_ID,
                "📩 <b>Yangi taklif / reklama murojaati!</b>\n\n"
                f"👤 <b>Foydalanuvchi:</b> {message.from_user.first_name} ({username_part})\n"
                f"🆔 <b>ID:</b> <code>{user_id}</code>\n"
                f"📝 <b>Xabar:</b>\n{text}"
            )
            bot.send_message(
                message.chat.id,
                "✅ Xabaringiz adminga yuborildi! Tez orada ko‘rib chiqiladi.",
                reply_markup=main_menu_keyboard()
            )
        except Exception as e:
            bot.send_message(
                message.chat.id,
                "⚠️ Xabarni yuborishda xatolik yuz berdi. Keyinroq urinib ko‘ring.",
                reply_markup=main_menu_keyboard()
            )
            print(f"Adminga murojaat yuborishda xato: {e}")
        return

    if text.isdigit():
        send_movie_by_code(user_id, message.chat.id, text)
    elif len(text) >= 2:
        search_movies_by_name(message.chat.id, text)
    else:
        bot.send_message(
            message.chat.id,
            "🔎 Iltimos, kino <b>kodini</b> (masalan: <code>1</code>) yoki kamida 2 harfli <b>nomini</b> yuboring.",
            reply_markup=main_menu_keyboard()
        )


if __name__ == "__main__":
    Thread(target=run_web, daemon=True).start()
    print("Infinity Kino Bot + Web server ishga tushdi...")
    bot.infinity_polling(skip_pending=True)
