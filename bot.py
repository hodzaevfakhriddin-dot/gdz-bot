import os
import asyncio
import base64
import sqlite3
import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, LabeledPrice, PreCheckoutQuery, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from aiogram.filters import Command

BOT_TOKEN = "9159602437:AAH411PGBmppj_8heHvy_Ik86e312AxwbQo"
OPENROUTER_KEY = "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"
PAYME_TOKEN = "371317599:TEST:1798802162203"
ADMIN_ID = 8851105473

# Цена за 10 решений в сумах (5 000 сум)
PRICE_UZS = 5000

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

conn = sqlite3.connect("users.db")
cur = conn.cursor()
cur.execute("CREATE TABLE IF NOT EXISTS users (uid INTEGER PRIMARY KEY, credits INTEGER DEFAULT 0, model TEXT DEFAULT 'qwen/qwen2.5-vl-72b-instruct:free')")
conn.commit()

def get_user(uid):
    cur.execute("SELECT credits, model FROM users WHERE uid = ?", (uid,))
    row = cur.fetchone()
    if not row:
        cur.execute("INSERT INTO users (uid, credits) VALUES (?, 0)", (uid,))
        conn.commit()
        return 0, 'qwen/qwen2.5-vl-72b-instruct:free'
    return row[0], row[1]

def add_credits(uid, amount):
    get_user(uid)
    cur.execute("UPDATE users SET credits = credits + ? WHERE uid = ?", (amount, uid))
    conn.commit()

def set_model(uid, model_name):
    get_user(uid)
    cur.execute("UPDATE users SET model = ? WHERE uid = ?", (model_name, uid))
    conn.commit()

@dp.message(Command("start"))
async def cmd_start(message: Message):
    uid = message.from_user.id
    credits, model = get_user(uid)
    
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Купить 10 решений ({PRICE_UZS:,} сум)".replace(",", " "), callback_data="buy_10")],
        [InlineKeyboardButton(text="Выбрать нейросеть 🤖", callback_data="choose_model")]
    ])
    
    if uid == ADMIN_ID:
        await message.answer(
            f"👑 Привет, Создатель! Для тебя доступ **безлимитный и бесплатный**.\n"
            f"Текущая модель: `{model}`\n\nОтправь фото контрольной или напиши задачу текстом!",
            reply_markup=kb, parse_mode="Markdown"
        )
    else:
        await message.answer(
            f"👋 Привет! Я ИИ-решебник контрольных и ДЗ.\n"
            f"Твой баланс: **{credits} решений**.\n\n"
            f"Отправь фото задания или пополни баланс картой Uzcard/Humo:",
            reply_markup=kb, parse_mode="Markdown"
        )

@dp.callback_query(F.data == "choose_model")
async def choose_model(callback: CallbackQuery):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Qwen 2.5 VL (Бесплатная, фото)", callback_data="m_qwen")],
        [InlineKeyboardButton(text="Qwen 2.5 VL + Поиск (:online)", callback_data="m_qwen_on")],
        [InlineKeyboardButton(text="GPT-6.3 Astra + Поиск (:online)", callback_data="m_astra")],
        [InlineKeyboardButton(text="Gemini 2.5 Pro + Поиск (:online)", callback_data="m_gemini")]
    ])
    await callback.message.edit_text("Выберите модель (режим :online требует баланса на OpenRouter):", reply_markup=kb)

@dp.callback_query(F.data.startswith("m_"))
async def save_model(callback: CallbackQuery):
    models = {
        "m_qwen": "qwen/qwen2.5-vl-72b-instruct:free",
        "m_qwen_on": "qwen/qwen2.5-vl-72b-instruct:free:online",
        "m_astra": "openai/gpt-6.3-astra:online",
        "m_gemini": "google/gemini-2.5-pro:online"
    }
    chosen = models[callback.data]
    set_model(callback.from_user.id, chosen)
    await callback.message.edit_text(f"✅ Выбрана модель:\n`{chosen}`\n\nОтправьте фото задачи!", parse_mode="Markdown")

@dp.callback_query(F.data == "buy_10")
async def send_invoice(callback: CallbackQuery):
    await callback.message.answer_invoice(
        title="Пакет на 10 решений",
        description="Распознавание фото и пошаговое решение задач по всем предметам",
        payload="pack_10",
        provider_token=PAYME_TOKEN,
        currency="UZS",
        prices=[LabeledPrice(label="10 решений", amount=PRICE_UZS * 100)]
    )
    await callback.answer()

@dp.pre_checkout_query()
async def process_pre_checkout(query: PreCheckoutQuery):
    await query.answer(ok=True)

@dp.message(F.successful_payment)
async def success_payment(message: Message):
    uid = message.from_user.id
    add_credits(uid, 10)
    credits, _ = get_user(uid)
    await message.answer(f"🎉 Оплата прошла успешно! Ваш баланс: **{credits} решений**.", parse_mode="Markdown")

async def ask_openrouter(uid, content_list):
    _, model = get_user(uid)
    endpoint = "/".join(["https://openrouter.ai", "api", "v1", "chat", "completions"])
    headers = {"Authorization": f"Bearer {OPENROUTER_KEY}", "Content-Type": "application/json"}
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": content_list}]
    }
    async with aiohttp.ClientSession() as session:
        async with session.post(endpoint, headers=headers, json=payload) as resp:
            data = await resp.json()
            if "error" in data:
                return f"Ошибка API: {data['error'].get('message', 'Неизвестная ошибка')}"
            return data["choices"][0]["message"]["content"]

@dp.message(F.photo)
async def handle_photo(message: Message):
    uid = message.from_user.id
    credits, _ = get_user(uid)
    if uid != ADMIN_ID:
        if credits <= 0:
            await message.answer("❌ У вас закончились решения. Нажмите /start, чтобы купить пакет через Payme.")
            return
        add_credits(uid, -1)

    wait_msg = await message.answer("🔍 Изучаю фото и решаю задачу...")
    photo = message.photo[-1]
    file_info = await bot.get_file(photo.file_id)
    file_bytes = await bot.download_file(file_info.file_path)
    b64_img = base64.b64encode(file_bytes.read()).decode("utf-8")

    content = [
        {"type": "text", "text": "Ты опытный репетитор. Внимательно распознай задание или контрольную с фото и напиши понятное пошаговое решение на русском языке с итоговым ответом."},
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_img}"}}
    ]
    answer = await ask_openrouter(uid, content)
    await wait_msg.edit_text(answer[:4000])

@dp.message(F.text)
async def handle_text(message: Message):
    if message.text.startswith("/"):
        return
    uid = message.from_user.id
    credits, _ = get_user(uid)
    if uid != ADMIN_ID:
        if credits <= 0:
            await message.answer("❌ У вас закончились решения. Нажмите /start, чтобы купить пакет через Payme.")
            return
        add_credits(uid, -1)

    wait_msg = await message.answer("🔍 Решаю задачу...")
    content = [{"type": "text", "text": f"Ты репетитор. Реши задачу пошагово на русском языке:\n{message.text}"}]
    answer = await ask_openrouter(uid, content)
    await wait_msg.edit_text(answer[:4000])

async def health_check(request):
    return web.Response(text="Bot is running!")

async def main():
    app = web.Application()
    app.router.add_get("/", health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 8000))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
