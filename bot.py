"""
KhusainovUzBot — shaxsiy bot
  • 💼 Xizmatlar, 🗂 Portfolio, 🔗 Ijtimoiy tarmoqlar
  • ✉️ Murojaat — foydalanuvchi xabari adminga boradi, admin "Reply" qilib javob beradi
  • 🤖 AI yordamchi — Gemini API orqali (GEMINI_API_KEY bo'lmasa o'chiq turadi)
Render'da webhook bilan ishlaydi, lokalda esa polling bilan.
"""
import asyncio
import hashlib
import html
import json
import logging
import os
import re
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from aiohttp import ClientSession, ClientTimeout, web
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatAction, ParseMode
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (BotCommand, InlineKeyboardButton, InlineKeyboardMarkup,
                           KeyboardButton, Message, ReplyKeyboardMarkup)
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

logging.basicConfig(level=logging.INFO)

# ───────────── Sozlamalar (Render → Environment) ─────────────
BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.environ["ADMIN_ID"])
BASE_URL = os.getenv("WEBHOOK_BASE") or os.getenv("RENDER_EXTERNAL_URL")  # Render o'zi beradi
PORT = int(os.getenv("PORT", "10000"))
GEMINI_KEY = re.sub(r"\s+", "", os.getenv("GEMINI_API_KEY", "")).strip("\"'") or None  # bo'sh joy/yangi qatorlarni olib tashlaydi
GEMINI_MODEL = re.sub(r"\s+", "", os.getenv("GEMINI_MODEL", "")) or "gemini-3.5-flash-lite"

WEBHOOK_PATH = "/webhook"
TZ = timezone(timedelta(hours=5))  # Toshkent vaqti
WEBHOOK_SECRET = hashlib.sha256(BOT_TOKEN.encode()).hexdigest()[:32]

# ───────────── Kontent (o'zingizga moslab tahrirlang) ─────────────
SERVICES_TEXT = (
    "<b>💼 Xizmatlarim</b>\n\n"
    "🌐 <b>Veb-saytlar</b> — landing, portfolio, biznes sayt\n"
    "📱 <b>Mobil ilovalar</b> — Android ilovalar\n"
    "🤖 <b>Telegram botlar</b> — to'lov, kurs, admin panelli botlar\n"
    "🎬 <b>Video montaj</b> — reels, reklama, mobilografiya\n"
    "✨ <b>AI kontent</b> — AI rasm, video va kreativlar\n"
    "📣 <b>SMM va grafik dizayn</b>\n\n"
    "Narx loyihaga qarab kelishiladi — <b>✉️ Murojaat</b> orqali yozing."
)

PORTFOLIO = [  # (nomi, havola) — yangi ishlarni shu yerga qo'shing
    ("🌐 khusainov.uz", "https://khusainov.uz"),
    ("🎸 Gitara chalishni o'rganish bot", "https://t.me/guitaruz_bot"),
]

SOCIALS = [
    ("📸 Instagram", "https://instagram.com/xusainavv"),
    ("✈️ Telegram", "https://t.me/xusainavv"),
    ("🎵 TikTok", "https://www.tiktok.com/@xusainav"),
    ("📘 Facebook", "https://facebook.com/xusainav"),
    ("🌐 Sayt", "https://khusainov.uz"),
]

AI_SYSTEM_PROMPT = (
    "Sen Khusainov.uz brendining AI yordamchisisan va Khusainovning Telegram botida ishlaysan. "
    "Egang haqida gapirganda FAQAT 'Khusainov' yoki 'Khusainov.uz' deb ayt. "
    "Uning to'liq ismi, familiyasi yoki boshqa shaxsiy ma'lumotlarini hech qachon aytma va taxmin ham qilma; "
    "so'rashsa, 'Men uni Khusainov deb tanishtiraman' deb muloyim javob ber. "
    "O'zingni tanishtirganda: 'Men Khusainov.uz AI yordamchisiman' de. "
    "Khusainov — O'zbekistonlik mustaqil dasturchi va kreator: veb-sayt va mobil ilova yaratadi, "
    "Telegram botlar yozadi, professional video montaj, mobilografiya, AI kreativ kontent, SMM va "
    "grafik dizayn bilan shug'ullanadi. Sayti: khusainov.uz. "
    "Foydalanuvchi qaysi tilda yozsa, o'sha tilda qisqa va samimiy javob ber. "
    "Aniq narx yoki muddat va'da qilma — ular loyihaga qarab kelishiladi. "
    "Buyurtma yoki jiddiy kelishuv uchun '✉️ Murojaat' tugmasi orqali Khusainovga yozishni tavsiya qil. "
    "Bilmagan narsangni o'ylab topma."
)

# ───────────── Tugmalar ─────────────
BTN_SERVICES = "💼 Xizmatlar"
BTN_PORTFOLIO = "🗂 Portfolio"
BTN_SOCIAL = "🔗 Ijtimoiy tarmoqlar"
BTN_CONTACT = "✉️ Murojaat"
BTN_AI = "🤖 AI yordamchi"
BTN_BACK = "⬅️ Menyu"

MAIN_KB = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text=BTN_SERVICES), KeyboardButton(text=BTN_PORTFOLIO)],
        [KeyboardButton(text=BTN_CONTACT), KeyboardButton(text=BTN_AI)],
        [KeyboardButton(text=BTN_SOCIAL)],
    ],
    resize_keyboard=True,
)
BACK_KB = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=BTN_BACK)]], resize_keyboard=True)


def link_kb(items):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, url=u)] for t, u in items])


class Mode(StatesGroup):
    contact = State()
    ai = State()


router = Router()
reply_map: dict[int, int] = {}                     # admin chatidagi xabar id → foydalanuvchi id
ai_history = defaultdict(lambda: deque(maxlen=12))  # foydalanuvchi id → oxirgi xabarlar
seen_users: set[int] = set()
http: ClientSession | None = None


# ───────────── Asosiy menyu ─────────────
@router.message(CommandStart())
async def start(message: Message, state: FSMContext, bot: Bot):
    await state.clear()
    u = message.from_user
    await message.answer(
        f"Assalomu alaykum, <b>{html.escape(u.first_name)}</b>! 👋\n\n"
        "Men <b>Khusainov</b>ning shaxsiy botiman. Quyidagi menyudan tanlang 👇",
        reply_markup=MAIN_KB,
    )
    if u.id != ADMIN_ID:
        await notify_admin_start(bot, message)


async def notify_admin_start(bot: Bot, message: Message):
    """Har bir /start haqida adminga xabar yuboradi."""
    u = message.from_user
    is_new = u.id not in seen_users
    seen_users.add(u.id)
    title = "🆕 <b>Yangi obunachi!</b>" if is_new else "🔁 <b>Qayta /start bosdi</b>"
    uname = f"@{u.username}" if u.username else "yo'q"
    now = datetime.now(TZ).strftime("%d.%m.%Y %H:%M")
    text = (
        f"{title}\n\n"
        f"👤 Ism: <a href=\"tg://user?id={u.id}\">{html.escape(u.full_name)}</a>\n"
        f"🔗 Username: {uname}\n"
        f"🆔 ID: <code>{u.id}</code>\n"
        f"🌐 Til: {u.language_code or '—'}\n"
        f"🕒 Vaqt: {now}\n\n"
        "<i>Salom yozish uchun shu xabarga Reply qiling.</i>"
    )
    try:
        await bot.send_message(ADMIN_ID, text)
    except Exception:
        logging.exception("Adminga /start xabari yuborilmadi")


@router.message(F.text == BTN_BACK)
async def back(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Bosh menyu 👇", reply_markup=MAIN_KB)


# ───────────── Admin javobi (Reply orqali) ─────────────
@router.message(F.chat.id == ADMIN_ID, F.reply_to_message)
async def admin_reply(message: Message):
    src = message.reply_to_message
    user_id = reply_map.get(src.message_id)
    if not user_id:
        m = re.search(r"ID:\s*(\d+)", src.text or src.caption or "")
        user_id = int(m.group(1)) if m else None
    if not user_id:
        await message.reply("⚠️ Bu xabar qaysi foydalanuvchiga tegishli ekanini topa olmadim.")
        return
    try:
        await message.copy_to(user_id)
        await message.reply("✅ Yuborildi")
    except Exception as e:
        await message.reply(f"❌ Yuborilmadi: {html.escape(str(e))}")


# ───────────── Menyu bo'limlari ─────────────
@router.message(F.text == BTN_SERVICES)
async def services(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(SERVICES_TEXT, reply_markup=MAIN_KB)


@router.message(F.text == BTN_PORTFOLIO)
async def portfolio(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("<b>🗂 Ishlarimdan namunalar:</b>", reply_markup=link_kb(PORTFOLIO))


@router.message(F.text == BTN_SOCIAL)
async def socials(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("<b>🔗 Meni kuzatib boring:</b>", reply_markup=link_kb(SOCIALS))


@router.message(F.text == BTN_CONTACT)
async def contact(message: Message, state: FSMContext):
    await state.set_state(Mode.contact)
    await message.answer(
        "✉️ Xabaringizni yozing — matn, rasm, video yoki ovozli xabar bo'lishi mumkin.\n"
        "Men uni to'g'ridan-to'g'ri o'qiyman va shu yerda javob beraman.",
        reply_markup=BACK_KB,
    )


@router.message(F.text == BTN_AI)
async def ai_mode(message: Message, state: FSMContext):
    if not GEMINI_KEY:
        await message.answer("🤖 AI yordamchi hozircha o'chiq. ✉️ Murojaat orqali yozing.", reply_markup=MAIN_KB)
        return
    await state.set_state(Mode.ai)
    ai_history.pop(message.from_user.id, None)
    await message.answer(
        "🤖 AI yordamchi tayyor! Xizmatlar, narxlar yoki loyihangiz haqida savol bering.\n"
        "Chiqish uchun ⬅️ Menyu ni bosing.",
        reply_markup=BACK_KB,
    )


# ───────────── Murojaat rejimi ─────────────
@router.message(Mode.contact)
async def relay_to_admin(message: Message, bot: Bot):
    u = message.from_user
    uname = f" @{u.username}" if u.username else ""
    header = await bot.send_message(
        ADMIN_ID,
        f"📩 <b>Yangi murojaat</b>\n👤 {html.escape(u.full_name)}{uname}\n🆔 ID: <code>{u.id}</code>\n"
        "<i>Javob berish uchun shu yoki keyingi xabarga Reply qiling.</i>",
    )
    copied = await message.copy_to(ADMIN_ID, reply_to_message_id=header.message_id)
    reply_map[header.message_id] = u.id
    reply_map[copied.message_id] = u.id
    if len(reply_map) > 5000:  # xotira to'lib ketmasin
        for k in list(reply_map)[:1000]:
            reply_map.pop(k, None)
    await message.answer("✅ Xabaringiz yetkazildi. Tez orada javob beraman!")


# ───────────── AI rejimi ─────────────
async def ask_gemini(user_id: int, text: str) -> str:
    if http is None:
        raise RuntimeError("HTTP sessiya ochilmagan (on_startup ishlamagan)")
    hist = ai_history[user_id]
    hist.append({"role": "user", "parts": [{"text": text}]})
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    body = {"system_instruction": {"parts": [{"text": AI_SYSTEM_PROMPT}]}, "contents": list(hist)}
    try:
        async with http.post(url, json=body, headers={"x-goog-api-key": GEMINI_KEY.strip()}) as r:
            status, raw = r.status, await r.text()
    except Exception as e:
        hist.pop()
        raise RuntimeError(f"Gemini'ga ulanib bo'lmadi: {e!r}") from e
    try:
        data = json.loads(raw)
    except ValueError:
        data = {}
    if status != 200:
        hist.pop()
        msg = (data.get("error") or {}).get("message") or raw[:300]
        raise RuntimeError(f"Gemini {status}: {msg}")
    cands = data.get("candidates") or []
    parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
    answer = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
    if not answer:
        hist.pop()
        reason = (cands[0].get("finishReason") if cands else None) or \
                 (data.get("promptFeedback") or {}).get("blockReason") or "noma'lum"
        raise RuntimeError(f"Gemini bo'sh javob qaytardi (sabab: {reason})")
    hist.append({"role": "model", "parts": [{"text": answer}]})
    return answer


@router.message(Mode.ai, F.text)
async def ai_chat(message: Message, bot: Bot):
    await bot.send_chat_action(message.chat.id, ChatAction.TYPING)
    try:
        answer = await ask_gemini(message.from_user.id, message.text)
    except Exception as e:
        logging.exception("AI xatosi")
        if message.from_user.id == ADMIN_ID:
            answer = f"⚠️ AI xatosi (bu faqat sizga ko'rinadi):\n{e}"
        else:
            answer = "⚠️ AI hozir javob bera olmadi. Birozdan keyin urinib ko'ring yoki ✉️ Murojaat orqali yozing."
    for i in range(0, len(answer), 4000):
        await message.answer(answer[i:i + 4000], parse_mode=None)


@router.message(Mode.ai)
async def ai_non_text(message: Message):
    await message.answer("🤖 AI faqat matnli savollarga javob beradi.")


# ───────────── Qolgan hamma narsa ─────────────
@router.message()
async def fallback(message: Message):
    await message.answer("Menyudan tanlang 👇", reply_markup=MAIN_KB)


# ───────────── Ishga tushirish ─────────────
dp = Dispatcher()
dp.include_router(router)


async def on_startup(bot: Bot):
    global http
    http = ClientSession(timeout=ClientTimeout(total=60))
    await bot.set_my_commands([BotCommand(command="start", description="Bosh menyu")])
    if BASE_URL:
        await bot.set_webhook(
            f"{BASE_URL}{WEBHOOK_PATH}",
            secret_token=WEBHOOK_SECRET,
            allowed_updates=dp.resolve_used_update_types(),
        )
        logging.info("Webhook o'rnatildi: %s%s", BASE_URL, WEBHOOK_PATH)


async def on_shutdown(bot: Bot):
    if http:
        await http.close()


async def health(_request):
    return web.Response(text="OK")


def main():
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)

    if not BASE_URL:  # lokal sinov
        async def run_polling():
            await bot.delete_webhook()
            await dp.start_polling(bot)
        asyncio.run(run_polling())
        return

    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_get("/health", health)
    SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=WEBHOOK_SECRET).register(app, path=WEBHOOK_PATH)
    setup_application(app, dp, bot=bot)
    web.run_app(app, host="0.0.0.0", port=PORT)


if __name__ == "__main__":
    main()
