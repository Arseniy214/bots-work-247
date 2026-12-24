import asyncio
import json
import logging
import os
import socket
import sys

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    Message,
)

from bio_config import ADMIN_ID, BIO_BOT_TOKEN, PROFILE_CONFIG

DATA_FILE = "bio_data.json"
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s]: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)


def load_data() -> dict:
    data = {
        "name": PROFILE_CONFIG.get("name", "Моё Имя"),
        "tagline": PROFILE_CONFIG.get("tagline", "Добро пожаловать"),
        "about": PROFILE_CONFIG.get("about", "Обо мне."),
        "services": PROFILE_CONFIG.get("services", "Мои услуги."),
        "photo_id": "",
        "links": [{"title": t, "url": u} for t, u in PROFILE_CONFIG.get("links", [])],
        "visitors": [],
        "messages_count": 0,
    }
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                data.update(json.load(f))
        except Exception as e:
            logger.warning("Ошибка чтения %s: %s", DATA_FILE, e)
    else:
        save_data(data)
    return data


def save_data(data: dict) -> None:
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def detect_proxy() -> str | None:
    for port in (10808, 10809, 1080, 7890, 2080):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                return f"socks5://127.0.0.1:{port}"
        except OSError:
            continue
    return None


class States(StatesGroup):
    user_msg = State()
    admin_reply = State()
    edit_field = State()
    link_title = State()
    link_url = State()
    broadcast = State()


def make_btn(text: str, target: str, style: str | None = None) -> InlineKeyboardButton:
    kwargs = {"text": text}
    if style:
        kwargs["style"] = style
    if target.startswith("http"):
        kwargs["url"] = target
    else:
        kwargs["callback_data"] = target
    return InlineKeyboardButton(**kwargs)


def kb(rows: list[list[tuple]]) -> InlineKeyboardMarkup:
    keyboard = []
    for row in rows:
        btn_row = []
        for item in row:
            text, target = item[0], item[1]
            style = item[2] if len(item) > 2 else None
            btn_row.append(make_btn(text, target, style))
        keyboard.append(btn_row)
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def main_kb(is_adm: bool, d: dict) -> InlineKeyboardMarkup:
    links = d.get("links", [])
    rows = [
        [("⚡ Услуги", "bio:services", "success"), ("◈ Обо мне", "bio:about", "primary")],
        [("✉ Написать мне / Заявка", "bio:contact")],
    ]
    for i in range(0, len(links), 2):
        pair = [(links[i]["title"], links[i]["url"])]
        if i + 1 < len(links):
            pair.append((links[i + 1]["title"], links[i + 1]["url"]))
        rows.append(pair)

    if is_adm:
        rows.append([("⚙ Админ-панель", "adm:menu", "danger")])
    return kb(rows)


def admin_kb() -> InlineKeyboardMarkup:
    return kb([
        [("✎ Имя", "adm:set:name"), ("✎ Подзаголовок", "adm:set:tagline")],
        [("✎ Обо мне", "adm:set:about"), ("✎ Услуги", "adm:set:services")],
        [("↗ Ссылки", "adm:links"), ("▣ Фото/Баннер", "adm:set:photo")],
        [("≡ Статистика", "adm:stats"), ("▸ Рассылка", "adm:bc")],
        [("‹ В меню профиля", "bio:home")],
    ])


def build_home_text(d: dict) -> str:
    return (
        f"🎉 <b>{d['name']}</b>\n"
        f"{d['tagline']}\n\n"
        f"Чтобы начать ваш путь, воспользуйтесь кнопками ниже"
    )


async def show_home(target: Message | CallbackQuery, is_adm: bool):
    d = load_data()
    text = build_home_text(d)
    markup = main_kb(is_adm, d)
    photo_id = d.get("photo_id")

    if isinstance(target, CallbackQuery):
        msg = target.message
        if photo_id and msg.photo:
            await msg.edit_media(
                media=InputMediaPhoto(media=photo_id, caption=text),
                reply_markup=markup,
            )
        elif not photo_id and not msg.photo:
            await msg.edit_text(text, reply_markup=markup)
        else:
            try:
                await msg.delete()
            except Exception:
                pass
            if photo_id:
                await target.bot.send_photo(msg.chat.id, photo_id, caption=text, reply_markup=markup)
            else:
                await target.bot.send_message(msg.chat.id, text, reply_markup=markup)
    else:
        if photo_id:
            await target.answer_photo(photo_id, caption=text, reply_markup=markup)
        else:
            await target.answer(text, reply_markup=markup)


dp = Dispatcher()


@dp.message(CommandStart())
async def cmd_start(m: Message, state: FSMContext):
    await state.clear()
    d = load_data()
    if m.from_user.id not in d["visitors"]:
        d["visitors"].append(m.from_user.id)
        save_data(d)
    await show_home(m, m.from_user.id == ADMIN_ID)


@dp.message(Command("admin"))
async def cmd_admin(m: Message, state: FSMContext):
    if m.from_user.id == ADMIN_ID:
        await state.clear()
        await m.answer("⚙ <b>Админ-панель Bio-бота</b>", reply_markup=admin_kb())


@dp.callback_query(F.data == "bio:home")
async def cb_home(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await show_home(c, c.from_user.id == ADMIN_ID)
    await c.answer()


@dp.callback_query(F.data.in_({"bio:about", "bio:services"}))
async def cb_section(c: CallbackQuery):
    d = load_data()
    key = c.data.split(":")[1]
    markup = kb([
        [("✉ Написать", "bio:contact", "success")],
        [("‹ Назад", "bio:home")],
    ])
    if c.message.photo:
        await c.message.edit_caption(caption=d[key], reply_markup=markup)
    else:
        await c.message.edit_text(text=d[key], reply_markup=markup)
    await c.answer()


@dp.callback_query(F.data == "bio:contact")
async def cb_contact(c: CallbackQuery, state: FSMContext):
    await state.set_state(States.user_msg)
    text = "✉ <b>Напишите ваше сообщение одним текстом:</b>"
    markup = kb([[("✕ Отмена", "bio:home", "danger")]])
    if c.message.photo:
        await c.message.edit_caption(caption=text, reply_markup=markup)
    else:
        await c.message.edit_text(text=text, reply_markup=markup)
    await c.answer()


@dp.message(States.user_msg)
async def on_user_msg(m: Message, state: FSMContext, bot: Bot):
    if not m.text:
        return await m.answer("Отправьте сообщение текстом:")
    await state.clear()
    d = load_data()
    d["messages_count"] = d.get("messages_count", 0) + 1
    save_data(d)
    u = m.from_user
    uname = f"@{u.username}" if u.username else "без ника"
    if ADMIN_ID:
        try:
            await bot.send_message(
                ADMIN_ID,
                f"✉ <b>Новая заявка!</b>\n• {u.full_name} ({uname}) | <code>{u.id}</code>\n\n{m.text}",
                reply_markup=kb([[("↩ Ответить", f"reply:{u.id}", "primary")]]),
            )
        except Exception as e:
            logger.error("Ошибка пересылки: %s", e)
    await m.answer("✓ <b>Сообщение отправлено!</b>", reply_markup=main_kb(u.id == ADMIN_ID, d))


@dp.callback_query(F.data.startswith("reply:"))
async def cb_reply(c: CallbackQuery, state: FSMContext):
    if c.from_user.id != ADMIN_ID:
        return await c.answer("Нет прав", show_alert=True)
    tid = int(c.data.split(":")[1])
    await state.update_data(tid=tid)
    await state.set_state(States.admin_reply)
    await c.message.answer(f"✎ Введите ответ для <code>{tid}</code>:", reply_markup=kb([[("✕ Отмена", "bio:home", "danger")]]))
    await c.answer()


@dp.message(States.admin_reply)
async def on_admin_reply(m: Message, state: FSMContext, bot: Bot):
    if m.from_user.id != ADMIN_ID or not m.text:
        return
    tid = (await state.get_data()).get("tid")
    await state.clear()
    d = load_data()
    try:
        await bot.send_message(tid, f"✉ <b>Ответ от {d['name']}:</b>\n\n{m.text}")
        await m.answer("✓ Ответ доставлен!")
    except Exception as e:
        await m.answer(f"⚠ Ошибка: {e}")


@dp.callback_query(F.data == "adm:menu")
async def cb_adm_menu(c: CallbackQuery, state: FSMContext):
    if c.from_user.id != ADMIN_ID:
        return await c.answer("Нет прав", show_alert=True)
    await state.clear()
    try:
        await c.message.delete()
    except Exception:
        pass
    await c.bot.send_message(c.message.chat.id, "⚙ <b>Админ-панель Bio-бота</b>", reply_markup=admin_kb())
    await c.answer()


@dp.callback_query(F.data.startswith("adm:set:"))
async def cb_adm_set(c: CallbackQuery, state: FSMContext):
    if c.from_user.id != ADMIN_ID:
        return
    field = c.data.split(":")[2]
    await state.update_data(field=field)
    await state.set_state(States.edit_field)
    prompts = {
        "name": "✎ Введите новое <b>Имя / Ник</b>:",
        "tagline": "✎ Введите новый <b>подзаголовок</b>:",
        "about": "✎ Введите новый текст <b>«Обо мне»</b>:",
        "services": "✎ Введите новый текст <b>«Услуги»</b>:",
        "photo": "▣ Отправьте <b>фото</b> для главного меню (или <code>-</code> чтобы убрать):",
    }
    await c.message.edit_text(prompts[field], reply_markup=kb([[("✕ Отмена", "adm:menu", "danger")]]))
    await c.answer()


@dp.message(States.edit_field)
async def on_edit_field(m: Message, state: FSMContext):
    if m.from_user.id != ADMIN_ID:
        return
    field = (await state.get_data()).get("field")
    d = load_data()
    if field == "photo":
        if m.photo:
            d["photo_id"] = m.photo[-1].file_id
        elif m.text and m.text.strip() == "-":
            d["photo_id"] = ""
        else:
            return await m.answer("Отправьте картинку как фото или знак <code>-</code>:")
    else:
        if not m.text:
            return await m.answer("Отправьте текст:")
        d[field] = m.html_text if field in ("about", "services") else m.text.strip()
    save_data(d)
    await state.clear()
    await m.answer("✓ Сохранено!", reply_markup=admin_kb())


@dp.callback_query(F.data == "adm:links")
async def cb_adm_links(c: CallbackQuery):
    if c.from_user.id != ADMIN_ID:
        return
    d = load_data()
    rows = [[(f"✕ {x['title']}", f"adm:del:{i}")] for i, x in enumerate(d.get("links", []))]
    rows += [[("+ Добавить ссылку", "adm:add_link", "success")], [("‹ В админку", "adm:menu")]]
    await c.message.edit_text("↗ <b>Управление ссылками:</b>", reply_markup=kb(rows))
    await c.answer()


@dp.callback_query(F.data.startswith("adm:del:"))
async def cb_adm_del(c: CallbackQuery):
    if c.from_user.id != ADMIN_ID:
        return
    idx = int(c.data.split(":")[2])
    d = load_data()
    if 0 <= idx < len(d.get("links", [])):
        d["links"].pop(idx)
        save_data(d)
    await cb_adm_links(c)


@dp.callback_query(F.data == "adm:add_link")
async def cb_adm_add_link(c: CallbackQuery, state: FSMContext):
    if c.from_user.id != ADMIN_ID:
        return
    await state.set_state(States.link_title)
    await c.message.edit_text("+ Введите <b>название кнопки</b>:", reply_markup=kb([[("✕ Отмена", "adm:menu", "danger")]]))
    await c.answer()


@dp.message(States.link_title)
async def on_link_title(m: Message, state: FSMContext):
    if m.from_user.id == ADMIN_ID and m.text:
        await state.update_data(title=m.text.strip())
        await state.set_state(States.link_url)
        await m.answer("↗ Введите <b>ссылку</b> (с https://):", reply_markup=kb([[("✕ Отмена", "adm:menu", "danger")]]))


@dp.message(States.link_url)
async def on_link_url(m: Message, state: FSMContext):
    if m.from_user.id != ADMIN_ID or not m.text:
        return
    url = m.text.strip()
    if not url.startswith("http"):
        return await m.answer("⚠ Ссылка должна начинаться с https://:")
    title = (await state.get_data()).get("title", "Ссылка")
    d = load_data()
    d.setdefault("links", []).append({"title": title, "url": url})
    save_data(d)
    await state.clear()
    await m.answer(f"✓ Кнопка <b>«{title}»</b> добавлена!", reply_markup=admin_kb())


@dp.callback_query(F.data == "adm:stats")
async def cb_adm_stats(c: CallbackQuery):
    if c.from_user.id != ADMIN_ID:
        return
    d = load_data()
    await c.message.edit_text(
        f"≡ <b>Статистика</b>\n\n• Посетителей: <b>{len(d.get('visitors', []))}</b>\n• Заявок: <b>{d.get('messages_count', 0)}</b>",
        reply_markup=admin_kb(),
    )
    await c.answer()


@dp.callback_query(F.data == "adm:bc")
async def cb_adm_bc(c: CallbackQuery, state: FSMContext):
    if c.from_user.id != ADMIN_ID:
        return
    await state.set_state(States.broadcast)
    await c.message.edit_text("▸ Введите текст рассылки всем посетителям:", reply_markup=kb([[("✕ Отмена", "adm:menu", "danger")]]))
    await c.answer()


@dp.message(States.broadcast)
async def on_bc(m: Message, state: FSMContext, bot: Bot):
    if m.from_user.id != ADMIN_ID or not m.text:
        return
    await state.clear()
    sent = 0
    for uid in load_data().get("visitors", []):
        if uid != ADMIN_ID:
            try:
                await bot.send_message(uid, m.html_text)
                sent += 1
            except Exception:
                pass
    await m.answer(f"✓ Доставлено: <b>{sent}</b> чел.", reply_markup=admin_kb())


async def main():
    if not BIO_BOT_TOKEN or "ВСТАВЬТЕ_СЮДА" in BIO_BOT_TOKEN:
        return logger.error("Укажите BIO_BOT_TOKEN в bio_config.py!")
    proxy = detect_proxy()
    bot = Bot(
        token=BIO_BOT_TOKEN,
        session=AiohttpSession(proxy=proxy) if proxy else None,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    logger.info("Bio-бот запущен!")
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())

