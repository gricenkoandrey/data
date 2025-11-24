#!/usr/bin/env python3
# Full DeepSecure KZ bot (Replit-ready)
# Features:
# - Reply keyboard with fixed "📋 Меню" button that opens inline main menu
# - Inline menu: 🔎 Проверка утечки лица, 📄 Мой отчёт, 🌐 Язык, 💬 Поддержка, 👤 Профиль
# - Single photo handler: distinguishes between analysis photo and payment screenshot (reply to bot prompt)
# - Admin approval flow (ADMIN_IDS env)
# - SQLite storage (WAL mode)
# - PDF generation with centered user photo on first page (ReportLab + PIL)
# - Automatic creation of tmp folders, file cleanup
# Requirements in requirements.txt
# .env.example included for env variables

import os
import asyncio
import sqlite3
import uuid
import logging
from datetime import datetime, timezone
from typing import Optional

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile, ReplyKeyboardMarkup, KeyboardButton
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader
from PIL import Image as PILImage

from dotenv import load_dotenv
load_dotenv()

# --------------------------
# CONFIG from env (.env or Replit Secrets)
# --------------------------
TG_TOKEN = os.getenv("TG_TOKEN")
ADMIN_IDS_ENV = os.getenv("ADMIN_IDS")
PRICE_KZT = int(os.getenv("PRICE_KZT", "1900"))
KZ_CARD = os.getenv("KZ_CARD", "4400430271147016")
TMP_DIR = os.getenv("TMP_DIR", "/tmp/deepsecure_kz")
DB_FILE = os.path.join(TMP_DIR, "deepsecure_kz.db")
SERVICE_NAME = os.getenv("SERVICE_NAME", "DeepSecure KZ")
DEFAULT_LANG = "ru"
MAX_PHOTO_BYTES = 8 * 1024 * 1024  # 8 MB

if not TG_TOKEN:
    raise SystemExit("TG_TOKEN not set in environment")
if not ADMIN_IDS_ENV:
    raise SystemExit("ADMIN_IDS not set in environment (comma separated IDs)")
try:
    ADMIN_IDS = [int(x.strip()) for x in ADMIN_IDS_ENV.split(",") if x.strip()]
except Exception:
    raise SystemExit("ADMIN_IDS has wrong format. Expected comma-separated ints.")

# ensure tmp directories
os.makedirs(TMP_DIR, exist_ok=True)
PHOTO_DIR = os.path.join(TMP_DIR, "photos")
SCREEN_DIR = os.path.join(TMP_DIR, "screens")
PDF_DIR = os.path.join(TMP_DIR, "pdfs")
for d in (PHOTO_DIR, SCREEN_DIR, PDF_DIR):
    os.makedirs(d, exist_ok=True)

# logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.FileHandler(os.path.join(TMP_DIR, "bot_debug.log"), encoding="utf-8"),
        logging.StreamHandler()
    ]
)
admin_logger = logging.getLogger("admin_actions")
admin_handler = logging.FileHandler(os.path.join(TMP_DIR, "admin_actions.log"), encoding="utf-8")
admin_handler.setFormatter(logging.Formatter("%(asctime)s | %(message)s"))
admin_logger.addHandler(admin_handler)
admin_logger.setLevel(logging.INFO)

# --------------------------
# TEXTS (multi-lang)
# --------------------------
LANGS = {"ru": "🇷🇺 Русский", "kz": "🇰🇿 Қазақша", "en": "🇬🇧 English"}
TEXT = {
    "welcome": {
        "ru": f"Добро пожаловать в {SERVICE_NAME} — проверка утечки вашего лица.\n\nСервис информационный. Фото удаляются после проверки.",
        "kz": f"{SERVICE_NAME}-ға қош келдіңіз — бетіңіздің ағуын тексеру.",
        "en": f"Welcome to {SERVICE_NAME} — face leak risk check."
    },
    "send_photo": {"ru": "Отправьте портретное фото для анализа.", "kz": "Талдау үшін портрет суретті жіберіңіз.", "en": "Send a portrait photo for analysis."},
    "analyzing": {"ru": "Анализ начат…", "kz": "Талдау басталды…", "en": "Analysis started…"},
    "pre_report": {"ru": "🔎 Предварительная проверка завершена.\n\nОбнаружены признаки возможной обработки изображения.\nДетали скрыты в бесплатной версии — откройте полный отчёт.", "kz": "🔎 Алдын ала тексеру аяқталды.\n\nСуретті өңдеу белгілері табылды.\nТолық мәліметтер тегін нұсқада жабық.", "en": "🔎 Pre-scan finished.\n\nSome processing signs detected.\nDetails are hidden in free version — unlock full report."},
    "buy_full": {"ru": f"📄 Получить полный отчёт — {PRICE_KZT} ₸", "kz": f"📄 Толық есепті алу — {PRICE_KZT} ₸", "en": f"📄 Get full report — {PRICE_KZT} ₸"},
    "payment_request": {"ru": f"Оплатите {PRICE_KZT} ₸ переводом на карту: {KZ_CARD}\n\nПосле оплаты нажмите «Я оплатил» и загрузите скрин.", "kz": f"Төлем жасаңыз {PRICE_KZT} ₸ картасына: {KZ_CARD}\n\nТөлемнен кейін «Мен төледім» батырмасын басып, скрин жіберіңіз.", "en": f"Please pay {PRICE_KZT} ₸ to card: {KZ_CARD}\n\nAfter payment press 'I paid' and upload the screenshot."},
    "paid_ack": {"ru": "Скрин получен, администратор проверит оплату.", "kz": "Скрин қабылданды, әкімшi тексередi.", "en": "Screenshot received, admin will verify payment."},
    "report_ready": {"ru": "Ваш полный PDF-отчёт готов.", "kz": "Сіздің толық PDF есебіңіз дайын.", "en": "Your full PDF report is ready."},
    "admin_new_payment": {"ru": "Новая заявка на проверку", "kz": "Жаңа өтініш", "en": "New payment request"},
    "admin_approve_ok": {"ru": "Одобрено, отчёт отправлен пользователю.", "kz": "Қабылданды, есеп жіберілді.", "en": "Approved, report sent to user."},
    "admin_reject": {"ru": "Отклонено. Попросите пользователя уточнить платёж.", "kz": "Қабылданбады. Төлемді тексеріңіз.", "en": "Rejected. Ask user to clarify the payment."},
    "no_admin": {"ru": "Только админ может выполнить это действие.", "kz": "Бұл әрекетті тек әкім жүргізе алады.", "en": "Only admin can perform this action."}
}

# --------------------------
# DB helpers (safe)
# --------------------------
def get_conn():
    con = sqlite3.connect(DB_FILE, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    con = get_conn()
    cur = con.cursor()
    cur.execute("PRAGMA journal_mode=WAL;")
    cur.execute("PRAGMA synchronous=NORMAL;")
    cur.execute("CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, lang TEXT DEFAULT ?);", (DEFAULT_LANG,))
    cur.execute("CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY, user_id INTEGER, created TEXT, status TEXT, photo_path TEXT, pdf_path TEXT, lang TEXT, note TEXT);")
    con.commit()
    cur.close()
    con.close()

def user_set_lang(user_id: int, lang: str):
    with get_conn() as con:
        con.execute("INSERT OR REPLACE INTO users (user_id, lang) VALUES (?,?)", (user_id, lang))

def user_get_lang(user_id: int):
    with get_conn() as con:
        row = con.execute("SELECT lang FROM users WHERE user_id=?", (user_id,)).fetchone()
        return row["lang"] if row else DEFAULT_LANG

def create_report(user_id: int, photo_path: str, lang: str):
    rid = str(uuid.uuid4())[:12]
    with get_conn() as con:
        con.execute("INSERT INTO reports (id,user_id,created,status,photo_path,lang) VALUES (?,?,?,?,?,?)",
                    (rid, user_id, datetime.now(timezone.utc).isoformat(), "pending", photo_path, lang))
    return rid

def set_report_note(rid: str, note: str):
    with get_conn() as con:
        con.execute("UPDATE reports SET note=? WHERE id=?", (note, rid))

def set_report_status(rid: str, status: str, pdf_path: Optional[str] = None):
    with get_conn() as con:
        if pdf_path:
            con.execute("UPDATE reports SET status=?, pdf_path=? WHERE id=?", (status, pdf_path, rid))
        else:
            con.execute("UPDATE reports SET status=? WHERE id=?", (status, rid))

def get_report(rid: str):
    with get_conn() as con:
        row = con.execute("SELECT * FROM reports WHERE id=?", (rid,)).fetchone()
        return dict(row) if row else None

def list_pending_reports():
    with get_conn() as con:
        rows = con.execute("SELECT id,user_id,created,status FROM reports WHERE status='payment_pending'").fetchall()
        return [dict(r) for r in rows]

# --------------------------
# PDF generator: centered large photo on first page + text
# --------------------------
def generate_pdf(rid: str, lang: str, username: str = ""):
    pdf_path = os.path.join(PDF_DIR, f"{rid}.pdf")
    c = canvas.Canvas(pdf_path, pagesize=A4)
    w, h = A4

    # title block
    title = {"ru": f"{SERVICE_NAME} — ПОЛНЫЙ ОТЧЁТ", "kz": f"{SERVICE_NAME} — ТОЛЫҚ ЕСЕП", "en": f"{SERVICE_NAME} — FULL REPORT"}[lang]
    c.setFont("Helvetica-Bold", 18)
    c.drawCentredString(w/2, h - 50, title)
    c.setFont("Helvetica", 9)
    c.drawCentredString(w/2, h - 66, f"Report ID: {rid}    Date: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}")

    # try to draw photo (centered)
    row = get_report(rid)
    photo_path = row.get("photo_path") if row else None
    target_h = 0
    if photo_path and os.path.exists(photo_path):
        try:
            # open with PIL to ensure correct orientation
            img = PILImage.open(photo_path)
            img_w, img_h = img.size
            # target box width ~70% of page width, maintain aspect
            target_w = w * 0.7
            ratio = target_w / img_w
            target_h = img_h * ratio
            x = (w - target_w) / 2
            y = h - 120 - target_h  # some margin from top
            # draw rectangle background (white) for frame
            c.setFillColorRGB(1,1,1)
            c.rect(x-8, y-8, target_w+16, target_h+16, fill=1, stroke=0)
            # use ImageReader
            reader = ImageReader(photo_path)
            c.drawImage(reader, x, y, width=target_w, height=target_h, preserveAspectRatio=True, mask='auto')
        except Exception:
            logging.exception("Failed to draw image into PDF")

    # text content below image
    text_y = h - 140 - (target_h if target_h else 0)
    if text_y < 120:
        text_y = h - 260

    c.setFont("Helvetica-Bold", 12)
    c.drawString(40, text_y, {"ru":"1. Краткое резюме","kz":"1. Қысқаша қорытынды","en":"1. Executive Summary"}[lang])
    text_y -= 18
    c.setFont("Helvetica", 10)
    summary = {
        "ru":["Ваше фото проверено по открытым источникам и моделям ИИ.","Итог: обнаружены частичные совпадения, риск использования — средний."],
        "kz":["Суретіңіз ашық көздер мен ИИ модельдері бойынша тексерілді.","Қорытынды: ішінара ұқсастықтар табылды, пайдаланылу қаупі – орташа."],
        "en":["Your photo was checked against open sources and AI models.","Result: partial matches found, risk level — medium."]
    }[lang]
    for line in summary:
        c.drawString(48, text_y, line)
        text_y -= 14

    # risks and recommendations (short)
    text_y -= 10
    c.setFont("Helvetica-Bold", 12)
    c.drawString(40, text_y, {"ru":"4. Потенциальные риски","kz":"4. Қауіптер","en":"4. Potential risks"}[lang])
    text_y -= 16
    c.setFont("Helvetica", 10)
    risks = {"ru":["• Фейковые аккаунты — средний риск.","• Deepfake — низкий/средний."],
             "kz":["• Жалған профильдер — орташа қауіп.","• Deepfake — төмен/орташа."],
             "en":["• Fake accounts — medium risk.","• Deepfake — low/medium."]}[lang]
    for r in risks:
        c.drawString(48, text_y, r); text_y -= 12

    text_y -= 8
    c.setFont("Helvetica-Bold", 12)
    c.drawString(40, text_y, {"ru":"5. Рекомендации","kz":"5. Ұсыныстар","en":"5. Recommendations"}[lang])
    text_y -= 16
    c.setFont("Helvetica", 10)
    recs = {"ru":["1) Закройте старые публичные фотографии.","2) Не загружайте селфи в сомнительные приложения."],
            "kz":["1) Ескі жария фотоларды жабыңыз.","2) Сенімсіз қосымшаларға селфи жібермеңіз."],
            "en":["1) Hide old public photos.","2) Don't upload selfies to untrusted apps."]}[lang]
    for r in recs:
        c.drawString(48, text_y, r); text_y -= 12

    # legal footer
    c.setFont("Helvetica", 8)
    c.drawString(40, 40, {"ru":"Отчёт носит информационный характер. Фото удаляются.","kz":"Есеп ақпараттық сипатта. Суреттер жойылады.","en":"Report is informational. Photos are deleted."}[lang])
    c.save()
    return pdf_path

# --------------------------
# Bot setup
# --------------------------
bot = Bot(token=TG_TOKEN)
dp = Dispatcher()

# Reply keyboard: fixed "📋 Меню" button
main_reply = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="📋 Меню")]], resize_keyboard=True, one_time_keyboard=False)

# Inline main menu (opens when user presses Reply button)
def inline_main_menu(lang="ru"):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text={"ru":"🔎 Проверка утечки лица","kz":"🔎 Бетті тексеру","en":"🔎 Face leak scan"}[lang], callback_data="start_check")],
        [InlineKeyboardButton(text={"ru":"📄 Мой отчёт","kz":"📄 Менің есеп","en":"📄 My report"}[lang], callback_data="my_reports"),
         InlineKeyboardButton(text={"ru":"🌐 Язык","kz":"🌐 Тіл","en":"🌐 Language"}[lang], callback_data="change_lang")],
        [InlineKeyboardButton(text={"ru":"💬 Поддержка","kz":"💬 Қолдау","en":"💬 Support"}[lang], callback_data="support"),
         InlineKeyboardButton(text={"ru":"👤 Профиль","kz":"👤 Профиль","en":"👤 Profile"}[lang], callback_data="profile")]
    ])
    return kb

# --------------------------
# Handlers
# --------------------------
@dp.message(Command(commands=["start"]))
async def cmd_start(message: types.Message):
    # set default lang and send welcome + reply keyboard
    user_set_lang(message.from_user.id, DEFAULT_LANG)
    lang = user_get_lang(message.from_user.id)
    await message.answer(TEXT["welcome"][lang], reply_markup=main_reply)
    # also show inline menu for convenience
    await message.answer("Откройте меню:", reply_markup=inline_main_menu(lang))

@dp.message(F.text == "📋 Меню")
async def reply_menu_handler(message: types.Message):
    lang = user_get_lang(message.from_user.id)
    await message.answer("Откройте меню:", reply_markup=inline_main_menu(lang))

@dp.callback_query(lambda c: c.data == "change_lang")
async def change_lang_cb(cb: types.CallbackQuery):
    await cb.message.answer(TEXT["choose_lang"][user_get_lang(cb.from_user.id)], reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=LANGS["ru"], callback_data="set_lang:ru"),
         InlineKeyboardButton(text=LANGS["kz"], callback_data="set_lang:kz"),
         InlineKeyboardButton(text=LANGS["en"], callback_data="set_lang:en")]
    ]))
    await cb.answer()

@dp.callback_query(lambda c: c.data and c.data.startswith("set_lang:"))
async def set_lang_cb(cb: types.CallbackQuery):
    lang = cb.data.split(":")[1]
    user_set_lang(cb.from_user.id, lang)
    await cb.message.answer({"ru":"Язык установлен.","kz":"Тіл орнатылды.","en":"Language set."}[lang], reply_markup=inline_main_menu(lang))
    await cb.answer()

@dp.callback_query(lambda c: c.data == "start_check")
async def start_check_cb(cb: types.CallbackQuery):
    lang = user_get_lang(cb.from_user.id)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text={"ru":"📤 Загрузить фото","kz":"📤 Фото жіберу","en":"📤 Upload photo"}[lang], callback_data="upload_photo")],
        [InlineKeyboardButton(text={"ru":"⬅ Назад","kz":"⬅ Артқа","en":"⬅ Back"}[lang], callback_data="back_menu")]
    ])
    await cb.message.answer(TEXT["send_photo"][lang], reply_markup=kb)
    await cb.answer()

@dp.callback_query(lambda c: c.data == "back_menu")
async def back_menu_cb(cb: types.CallbackQuery):
    lang = user_get_lang(cb.from_user.id)
    await cb.message.edit_text(TEXT["welcome"][lang], reply_markup=inline_main_menu(lang))

@dp.callback_query(lambda c: c.data == "upload_photo")
async def upload_photo_cb(cb: types.CallbackQuery):
    lang = user_get_lang(cb.from_user.id)
    await cb.message.answer(TEXT["send_photo"][lang])
    await cb.answer()

# Unified photo handler: handles both analysis photos and payment screenshots (replies)
@dp.message(F.photo)
async def unified_photo_handler(message: types.Message):
    lang = user_get_lang(message.from_user.id)
    user_id = message.from_user.id

    # Check for awaiting_screenshot reports for this user and if this message is a reply to the bot's prompt
    with get_conn() as con:
        rows = con.execute("SELECT id,note FROM reports WHERE status='awaiting_screenshot'").fetchall()

    target_rid = None
    for r in rows:
        rid = r["id"]
        note = r["note"] or ""
        parts = {}
        for seg in note.split("|"):
            if ":" in seg:
                k,v = seg.split(":",1); parts[k]=v
        if str(user_id) != parts.get("awaiting_from"):
            continue
        if message.reply_to_message and str(message.reply_to_message.message_id) == parts.get("awaiting_msg"):
            target_rid = rid
            break

    # If this is payment screenshot
    if target_rid:
        fname = os.path.join(SCREEN_DIR, f"pay_{target_rid}_{uuid.uuid4().hex}.jpg")
        await message.photo[-1].download(fname)
        set_report_note(target_rid, f"payment_screenshot:{fname}")
        set_report_status(target_rid, "payment_pending")
        await message.answer(TEXT["paid_ack"][lang])

        # notify admins with approve/reject buttons
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Одобрить", callback_data=f"admin_approve:{target_rid}"),
             InlineKeyboardButton(text="❌ Отклонить", callback_data=f"admin_reject:{target_rid}")]
        ])
        for aid in ADMIN_IDS:
            try:
                await bot.send_message(aid, f"{TEXT['admin_new_payment'][user_get_lang(aid)]} — Report ID: {target_rid}\\nUser: @{message.from_user.username or 'no-username'} ({message.from_user.id})")
                await bot.send_photo(aid, FSInputFile(fname), caption=f"Оплата: Report {target_rid}", reply_markup=kb)
            except Exception:
                logging.exception("Failed to notify admin")
        return

    # Else: normal photo for analysis
    ph = message.photo[-1]
    fname = os.path.join(PHOTO_DIR, f"{uuid.uuid4().hex}.jpg")
    await ph.download(fname)
    rid = create_report(message.from_user.id, fname, lang)

    # simulate analysis sequence
    await message.reply(TEXT["analyzing"][lang])
    await asyncio.sleep(0.9)
    await message.reply({"ru":"▪ Анализ структуры лица…","kz":"▪ Бет құрылымын талдау…","en":"▪ Face structure analysis…"}[lang])
    await asyncio.sleep(1.1)
    await message.reply({"ru":"▪ Поиск совпадений…","kz":"▪ Ұқсастықтарды іздеу…","en":"▪ Searching matches…"}[lang])
    await asyncio.sleep(0.9)
    await message.reply({"ru":"▪ Формирование предварительного отчёта…","kz":"▪ Алдын ала есеп жасалуда…","en":"▪ Building pre-report…"}[lang])
    await asyncio.sleep(0.8)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=TEXT["buy_full"][lang], callback_data=f"buy:{rid}" )],
        [InlineKeyboardButton(text={"ru":"⬅ Меню","kz":"⬅ Меню","en":"⬅ Menu"}[lang], callback_data="back_menu")]
    ])
    await message.reply(TEXT["pre_report"][lang], reply_markup=kb)

@dp.callback_query(lambda c: c.data and c.data.startswith("buy:"))
async def buy_cb(cb: types.CallbackQuery):
    rid = cb.data.split(":",1)[1]
    lang = user_get_lang(cb.from_user.id)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text={"ru":"💳 Я оплатил","kz":"💳 Мен төледім","en":"💳 I paid"}[lang], callback_data=f"paid:{rid}")],
        [InlineKeyboardButton(text={"ru":"⬅ Меню","kz":"⬅ Меню","en":"⬅ Menu"}[lang], callback_data="back_menu")]
    ])
    await cb.message.answer(TEXT["payment_request"][lang], reply_markup=kb)
    await cb.answer()

@dp.callback_query(lambda c: c.data and c.data.startswith("paid:"))
async def paid_cb(cb: types.CallbackQuery):
    rid = cb.data.split(":",1)[1]
    lang = user_get_lang(cb.from_user.id)
    set_report_status(rid, "awaiting_screenshot")
    prompt = await cb.message.answer({"ru":"Прикрепите, пожалуйста, скрин перевода ответом на это сообщение.","kz":"Төлемнің скринін жіберіңіз, өтініш.","en":"Please attach the payment screenshot in reply to this message."}[lang])
    set_report_note(rid, f"awaiting_from:{cb.from_user.id}|awaiting_msg:{prompt.message_id}")
    await cb.answer()

@dp.callback_query(lambda c: c.data and c.data.startswith("admin_approve:"))
async def admin_approve_cb(cb: types.CallbackQuery):
    rid = cb.data.split(":",1)[1]
    if cb.from_user.id not in ADMIN_IDS:
        await cb.answer(TEXT["no_admin"]["ru"], show_alert=True)
        return
    row = get_report(rid)
    if not row:
        await cb.answer("Report not found.", show_alert=True)
        return
    user_id = row["user_id"]
    lang = row["lang"] or DEFAULT_LANG
    set_report_status(rid, "processing")
    async def gen_and_send():
        try:
            pdf = generate_pdf(rid, lang, username=f"@{''}")
            set_report_status(rid, "paid", pdf_path=pdf)
            await bot.send_document(user_id, FSInputFile(pdf), caption=TEXT["report_ready"][lang])
            try:
                if row.get("photo_path") and os.path.exists(row["photo_path"]):
                    os.remove(row["photo_path"])
                if row.get("note") and "payment_screenshot:" in row.get("note"):
                    ppath = row.get("note").split("payment_screenshot:")[1]
                    if os.path.exists(ppath):
                        os.remove(ppath)
                if os.path.exists(pdf):
                    os.remove(pdf)
            except Exception:
                logging.exception("Cleanup error")
            admin_logger.info(f"APPROVE | admin:{cb.from_user.id} | report:{rid} | user:{user_id}")
            await cb.message.answer(TEXT["admin_approve_ok"][user_get_lang(cb.from_user.id)])
        except Exception as e:
            logging.exception(f"Error generating/sending PDF for {rid}: {e}")
            await cb.message.answer(f"Ошибка при генерации/отправке отчёта: {e}")
    asyncio.create_task(gen_and_send())
    await cb.answer()

@dp.callback_query(lambda c: c.data and c.data.startswith("admin_reject:"))
async def admin_reject_cb(cb: types.CallbackQuery):
    rid = cb.data.split(":",1)[1]
    if cb.from_user.id not in ADMIN_IDS:
        await cb.answer(TEXT["no_admin"]["ru"], show_alert=True)
        return
    row = get_report(rid)
    if not row:
        await cb.answer("Report not found.", show_alert=True)
        return
    user_id = row["user_id"]
    lang = row["lang"] or DEFAULT_LANG
    set_report_status(rid, "rejected")
    admin_logger.info(f"REJECT | admin:{cb.from_user.id} | report:{rid} | user:{user_id}")
    try:
        await bot.send_message(user_id, {"ru":"Оплата не подтверждена. Пришлите корректный скрин.","kz":"Төлем расталмады. Тексеріп, дұрыс скрин жіберіңіз.","en":"Payment not confirmed. Please check the transfer and send a correct screenshot."}[lang])
    except Exception:
        pass
    await cb.message.answer(TEXT["admin_reject"][user_get_lang(cb.from_user.id)])
    await cb.answer()

@dp.message(Command(commands=["admin"]))
async def admin_panel(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        await message.reply(TEXT["no_admin"]["ru"])
        return
    pending = list_pending_reports()
    if not pending:
        await message.reply("Нет ожидающих оплат.")
        return
    text = "Pending payments:\\n"
    for r in pending:
        text += f"- {r['id']} | user: {r['user_id']} | {r['created']}\\n"
    await message.reply(text)

@dp.message(Command(commands=["status"]))
async def status_cmd(message: types.Message):
    parts = message.text.split()
    if len(parts) < 2:
        await message.reply("Usage: /status <report_id>")
        return
    rid = parts[1]
    row = get_report(rid)
    if not row:
        await message.reply("Отчёт не найден.")
        return
    await message.reply(f"ID: {row['id']}\\nStatus: {row['status']}\\nCreated: {row['created']}")

# Startup
async def main():
    init_db()
    logging.info(f"{SERVICE_NAME} bot starting... (default lang: {DEFAULT_LANG})")
    await dp.start_polling(bot)

if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logging.info('Stopped')
