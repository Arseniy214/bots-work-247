import asyncio
import io
import os
from html import escape
import sqlite3
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    BufferedInputFile,
)
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment

# --- ЗАГРУЗКА ТОКЕНА ИЗ ОТДЕЛЬНОЙ ПАПКИ (config/token.txt) ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_DIR = os.path.join(BASE_DIR, "config")
TOKEN_FILE = os.path.join(CONFIG_DIR, "token.txt")


def load_token() -> str:
    os.makedirs(CONFIG_DIR, exist_ok=True)
    if not os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, "w", encoding="utf-8") as f:
            f.write("ВСТАВЬ_СЮДА_СВОЙ_ТОКЕН_ОТ_BOTFATHER")
        print(f"⚠️ Создан файл {TOKEN_FILE}. Открой его, вставь токен и запусти бота заново!")
        exit(1)

    with open(TOKEN_FILE, "r", encoding="utf-8") as f:
        token = f.read().strip()

    if not token or "ВСТАВЬ_СЮДА" in token:
        print(f"⚠️ В файле {TOKEN_FILE} не указан токен! Вставь токен от @BotFather и перезапусти.")
        exit(1)

    return token


BOT_TOKEN = load_token()
DB_PATH = os.path.join(BASE_DIR, "sales.db")

router = Router()


# --- БАЗА ДАННЫХ (SQLite) ---
def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sales (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                item_name TEXT,
                buy_price REAL,
                sell_price REAL,
                extra_cost REAL,
                profit REAL,
                note TEXT,
                photo_id TEXT,
                created_at TEXT
            )
        """)


def add_sale_db(user_id, item_name, buy_price, sell_price, extra_cost, note, photo_id):
    profit = sell_price - buy_price - extra_cost
    date_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute(
            """INSERT INTO sales 
               (user_id, item_name, buy_price, sell_price, extra_cost, profit, note, photo_id, created_at) 
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (user_id, item_name, buy_price, sell_price, extra_cost, profit, note, photo_id, date_str),
        )
        return profit, cur.lastrowid


def duplicate_sale_db(sale_id, user_id):
    sale = get_sale_by_id_db(sale_id, user_id)
    if not sale:
        return None
    _, name, buy_p, sell_p, extra_p, _, note, photo_id, _ = sale
    return add_sale_db(user_id, name, buy_p, sell_p, extra_p, note, photo_id)


def get_stats_db(user_id, days=None):
    with sqlite3.connect(DB_PATH) as conn:
        if days is not None:
            since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d 00:00:00")
            cur = conn.execute(
                """SELECT COUNT(*), COALESCE(SUM(sell_price), 0), COALESCE(SUM(buy_price + extra_cost), 0), COALESCE(SUM(profit), 0) 
                   FROM sales WHERE user_id = ? AND created_at >= ?""",
                (user_id, since),
            )
        else:
            cur = conn.execute(
                """SELECT COUNT(*), COALESCE(SUM(sell_price), 0), COALESCE(SUM(buy_price + extra_cost), 0), COALESCE(SUM(profit), 0) 
                   FROM sales WHERE user_id = ?""",
                (user_id,),
            )
        return cur.fetchone()


def get_sales_list_db(user_id, limit=10, offset=0, search=None):
    with sqlite3.connect(DB_PATH) as conn:
        if search:
            cur = conn.execute(
                """SELECT id, item_name, sell_price, profit, photo_id, created_at 
                   FROM sales WHERE user_id = ? AND item_name LIKE ? 
                   ORDER BY id DESC LIMIT ? OFFSET ?""",
                (user_id, f"%{search}%", limit, offset),
            )
        else:
            cur = conn.execute(
                """SELECT id, item_name, sell_price, profit, photo_id, created_at 
                   FROM sales WHERE user_id = ? ORDER BY id DESC LIMIT ? OFFSET ?""",
                (user_id, limit, offset),
            )
        return cur.fetchall()


def get_sale_by_id_db(sale_id, user_id):
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute(
            """SELECT id, item_name, buy_price, sell_price, extra_cost, profit, note, photo_id, created_at 
               FROM sales WHERE id = ? AND user_id = ?""",
            (sale_id, user_id),
        )
        return cur.fetchone()


def get_all_sales_db(user_id):
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute(
            """SELECT id, created_at, item_name, buy_price, extra_cost, sell_price, profit, note 
               FROM sales WHERE user_id = ? ORDER BY id DESC""",
            (user_id,),
        )
        return cur.fetchall()


def delete_sale_db(sale_id, user_id):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM sales WHERE id = ? AND user_id = ?", (sale_id, user_id))


# --- СОСТОЯНИЯ (FSM) ---
class AddSale(StatesGroup):
    item_name = State()
    buy_price = State()
    sell_price = State()
    extra_cost = State()
    note = State()
    photo = State()


class SearchSale(StatesGroup):
    query = State()


# --- КЛАВИАТУРЫ ---
def money(value: float, decimals: int = 0) -> str:
    return f"{value:,.{decimals}f}".replace(",", " ")


def main_menu_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✨ Записать продажу", callback_data="add_sale")],
        [
            InlineKeyboardButton(text="📚 Мои продажи", callback_data="list_0"),
            InlineKeyboardButton(text="🔎 Найти", callback_data="search_sale"),
        ],
        [
            InlineKeyboardButton(text="📊 Моя статистика", callback_data="stats_all"),
            InlineKeyboardButton(text="📤 Выгрузить Excel", callback_data="export_excel"),
        ],
    ])


def cancel_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")]
    ])


def format_date(date_str):
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d %H:%M:%S")
        return dt.strftime("%d.%m.%Y %H:%M")
    except Exception:
        return date_str


def format_profit_badge(profit: float) -> str:
    val = f"{abs(profit):,.0f}".replace(",", " ")
    if profit > 0:
        return f"🟢 +{val} ₽ в +"
    elif profit < 0:
        return f"🔴 -{val} ₽"
    return "⚪️ 0 ₽"


def get_total_plus_header(user_id: int) -> str:
    count, _, _, total_profit = get_stats_db(user_id, days=None)
    val = f"{abs(total_profit):,.0f}".replace(",", " ")
    if total_profit >= 0:
        return f"💰 <b>Всего в плюс: +{val} ₽</b> ({count} шт.)"
    return f"📉 <b>Общий итог: -{val} ₽</b> ({count} шт.)"


# --- ГЛАВНОЕ МЕНЮ ---
@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    count, revenue, _, profit = get_stats_db(message.from_user.id, days=0)
    total_count, _, _, total_profit = get_stats_db(message.from_user.id)
    name = escape(message.from_user.first_name or "")
    greeting = f"Привет, {name}! 👋\n" if name else "Привет! 👋\n"
    total_line = get_total_plus_header(message.from_user.id)
    await message.answer(
        f"{greeting}<b>Твой уголок продаж</b> ✨\n"
        f"Записывай сделки, следи за прибылью и радуйся цифрам.\n\n"
        f"<b>СЕГОДНЯ</b>\n"
        f"🧾 Сделок: <b>{count}</b>  ·  💸 Оборот: <b>{money(revenue)} ₽</b>\n"
        f"{format_profit_badge(profit)}\n\n"
        f"<b>ЗА ВСЁ ВРЕМЯ</b>\n"
        f"{format_profit_badge(total_profit)}  ·  {total_count} сделок\n\n"
        f"👇 <i>С чего начнём?</i>",
        parse_mode="HTML",
        reply_markup=main_menu_kb(),
    )


@router.callback_query(F.data == "main_menu")
async def go_main_menu(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    total_line = get_total_plus_header(callback.from_user.id)
    today_count, today_revenue, _, today_profit = get_stats_db(callback.from_user.id, days=0)
    text = (
        f"✨ <b>Твой уголок продаж</b>\n"
        f"{total_line}\n\n"
        f"<b>Сегодня</b> · {today_count} сделок · оборот {money(today_revenue)} ₽\n"
        f"{format_profit_badge(today_profit)}\n\n"
        f"👇 <i>Что делаем дальше?</i>"
    )
    if callback.message.photo:
        await callback.message.delete()
        await callback.message.answer(text, parse_mode="HTML", reply_markup=main_menu_kb())
    else:
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=main_menu_kb())


@router.callback_query(F.data == "cancel")
async def cancel_action(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text(
        "🚫 <b>Действие отменено.</b>\n\nВыбери следующее действие:",
        parse_mode="HTML",
        reply_markup=main_menu_kb(),
    )


# --- ПОШАГОВОЕ ДОБАВЛЕНИЯ ПРОДАЖИ ---
@router.callback_query(F.data == "add_sale")
async def start_add_sale(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AddSale.item_name)
    text = "📦 <b>Шаг 1 из 6</b> · Что продал?\n\nНапиши название товара или услуги:"
    if callback.message.photo:
        await callback.message.delete()
        await callback.message.answer(text, parse_mode="HTML", reply_markup=cancel_kb())
    else:
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=cancel_kb())


@router.message(AddSale.item_name)
async def process_name(message: Message, state: FSMContext):
    await state.update_data(item_name=message.text.strip())
    await state.set_state(AddSale.buy_price)
    await message.answer(
        "💸 <b>Шаг 2 из 6</b> · Себестоимость\n\nСколько вложил в товар? Напиши сумму в рублях:\n"
        "<i>Например: 1500</i>",
        parse_mode="HTML",
        reply_markup=cancel_kb(),
    )


@router.message(AddSale.buy_price)
async def process_buy_price(message: Message, state: FSMContext):
    try:
        price = float(message.text.replace(",", "."))
        if price < 0:
            raise ValueError
    except ValueError:
        await message.answer("⚠️ Введи корректное число (например, <code>1200</code>):", parse_mode="HTML")
        return

    await state.update_data(buy_price=price)
    await state.set_state(AddSale.sell_price)
    await message.answer(
        "💰 <b>Шаг 3 из 6</b> · Цена продажи\n\nЗа сколько продал? Напиши сумму в рублях:",
        parse_mode="HTML",
        reply_markup=cancel_kb(),
    )


@router.message(AddSale.sell_price)
async def process_sell_price(message: Message, state: FSMContext):
    try:
        price = float(message.text.replace(",", "."))
        if price < 0:
            raise ValueError
    except ValueError:
        await message.answer("⚠️ Введи корректное число (например, <code>2500</code>):", parse_mode="HTML")
        return

    await state.update_data(sell_price=price)
    await state.set_state(AddSale.extra_cost)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➡️ Без доп. расходов (0 ₽)", callback_data="zero_extra")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")],
    ])
    await message.answer(
        "🚚 <b>Шаг 4 из 6</b> · Дополнительные расходы\n\nДоставка, комиссия, упаковка? Напиши сумму или выбери вариант ниже:",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.callback_query(AddSale.extra_cost, F.data == "zero_extra")
async def process_zero_extra(callback: CallbackQuery, state: FSMContext):
    await state.update_data(extra_cost=0.0)
    await ask_note(callback.message, state, is_edit=True)


@router.message(AddSale.extra_cost)
async def process_extra_cost(message: Message, state: FSMContext):
    try:
        extra = float(message.text.replace(",", "."))
        if extra < 0:
            raise ValueError
    except ValueError:
        await message.answer("⚠️ Введи корректное число (например, <code>300</code>):", parse_mode="HTML")
        return

    await state.update_data(extra_cost=extra)
    await ask_note(message, state, is_edit=False)


async def ask_note(msg: Message, state: FSMContext, is_edit: bool):
    await state.set_state(AddSale.note)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏭ Пропустить заметку", callback_data="skip_note")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")],
    ])
    text = (
        "📝 <b>Шаг 5 из 6</b> · Заметка\n\nДобавь площадку, имя клиента или трек-номер — либо пропусти:"
    )
    if is_edit:
        await msg.edit_text(text, parse_mode="HTML", reply_markup=kb)
    else:
        await msg.answer(text, parse_mode="HTML", reply_markup=kb)


@router.callback_query(AddSale.note, F.data == "skip_note")
async def skip_note_handler(callback: CallbackQuery, state: FSMContext):
    await state.update_data(note="—")
    await ask_photo(callback.message, state, is_edit=True)


@router.message(AddSale.note)
async def process_note(message: Message, state: FSMContext):
    await state.update_data(note=message.text.strip())
    await ask_photo(message, state, is_edit=False)


async def ask_photo(msg: Message, state: FSMContext, is_edit: bool):
    await state.set_state(AddSale.photo)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏭ Сохранить без фото", callback_data="skip_photo")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")],
    ])
    text = "📸 <b>Шаг 6 из 6</b> · Фото\n\nПрикрепи фото товара или чека, если оно пригодится позже:"
    if is_edit:
        await msg.edit_text(text, parse_mode="HTML", reply_markup=kb)
    else:
        await msg.answer(text, parse_mode="HTML", reply_markup=kb)


@router.callback_query(AddSale.photo, F.data == "skip_photo")
async def skip_photo_handler(callback: CallbackQuery, state: FSMContext):
    await finalize_sale(callback, state, callback.from_user.id, photo_id=None)


@router.message(AddSale.photo, F.photo)
async def process_photo(message: Message, state: FSMContext):
    photo_id = message.photo[-1].file_id
    await finalize_sale(message, state, message.from_user.id, photo_id=photo_id)


@router.message(AddSale.photo)
async def invalid_photo(message: Message):
    await message.answer("⚠️ Пожалуйста, отправь именно <b>фотографию</b> или нажми «Сохранить без фото».", parse_mode="HTML")


async def finalize_sale(event, state: FSMContext, user_id: int, photo_id: str | None):
    data = await state.get_data()
    item_name = data["item_name"]
    buy_price = data["buy_price"]
    sell_price = data["sell_price"]
    extra_cost = data["extra_cost"]
    note = data["note"]

    profit, sale_id = add_sale_db(user_id, item_name, buy_price, sell_price, extra_cost, note, photo_id)
    margin = (profit / sell_price * 100) if sell_price > 0 else 0
    status_emoji = "🟢" if profit > 0 else ("🔴" if profit < 0 else "⚪️")
    total_line = get_total_plus_header(user_id)

    caption = (
        f"✅ <b>Продажа #{sale_id} сохранена!</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>Товар:</b> {escape(item_name)}\n"
        f"📉 <b>Закупка:</b> {buy_price:,.2f} ₽\n"
        f"🚚 <b>Доп. расходы:</b> {extra_cost:,.2f} ₽\n"
        f"📈 <b>Продажа:</b> {sell_price:,.2f} ₽\n"
        f"📝 <b>Заметка:</b> {escape(note)}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"{status_emoji} <b>С этой продажи: {profit:+,.2f} ₽</b> ({margin:.1f}%)\n"
        f"{total_line}"
    ).replace(",", " ")

    after_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Повторить эту продажу", callback_data=f"dup_{sale_id}_list_0")],
        [InlineKeyboardButton(text="📚 Открыть мои продажи", callback_data="list_0")],
        [InlineKeyboardButton(text="🏠 На главную", callback_data="main_menu")],
    ])

    await state.clear()

    if isinstance(event, CallbackQuery):
        await event.message.edit_text(caption, parse_mode="HTML", reply_markup=after_kb)
    else:
        if photo_id:
            await event.answer_photo(photo=photo_id, caption=caption, parse_mode="HTML", reply_markup=after_kb)
        else:
            await event.answer(caption, parse_mode="HTML", reply_markup=after_kb)


# --- СПИСОК ПРОДАЖ + ВСЯ СУММА В ПЛЮС + КНОПКА ПЛЮСИК ---
@router.callback_query(F.data.startswith("list_"))
async def show_sales_list(callback: CallbackQuery):
    offset = int(callback.data.split("_")[1])
    limit = 6
    sales = get_sales_list_db(callback.from_user.id, limit=limit, offset=offset)

    if not sales and offset == 0:
        text = "📭 <b>Список продаж пока пуст.</b>\n\nНажми «Добавить продажу», чтобы внести первую сделку."
        if callback.message.photo:
            await callback.message.delete()
            await callback.message.answer(text, parse_mode="HTML", reply_markup=main_menu_kb())
        else:
            await callback.message.edit_text(text, parse_mode="HTML", reply_markup=main_menu_kb())
        return

    total_line = get_total_plus_header(callback.from_user.id)
    lines = [
        f"📋 <b>Список продаж</b>",
        f"{total_line}",
        "━━━━━━━━━━━━━━━━━━",
    ]
    buttons = []

    for sale_id, name, sell_p, profit, photo_id, date_str in sales:
        cam = "📸 " if photo_id else ""
        badge = format_profit_badge(profit)
        lines.append(f"• {cam}<b>{escape(name)}</b> — {badge}")

        btn_label = f"{cam}{name[:18]} | {profit:+,.0f} ₽".replace(",", " ")
        buttons.append([
            InlineKeyboardButton(text=btn_label, callback_data=f"view_{sale_id}_{offset}"),
            InlineKeyboardButton(text="➕", callback_data=f"dup_{sale_id}_list_{offset}"),
        ])

    nav_row = []
    if offset > 0:
        nav_row.append(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"list_{max(0, offset - limit)}"))
    if len(sales) == limit:
        nav_row.append(InlineKeyboardButton(text="Вперёд ➡️", callback_data=f"list_{offset + limit}"))
    if nav_row:
        buttons.append(nav_row)

    buttons.append([InlineKeyboardButton(text="🔙 В главное меню", callback_data="main_menu")])

    lines.append("━━━━━━━━━━━━━━━━━━")
    lines.append("<i>Нажми на товар для фото/деталей или на «➕» для дубля.</i>")
    text = "\n".join(lines)
    kb = InlineKeyboardMarkup(inline_keyboard=buttons)

    if callback.message.photo:
        await callback.message.delete()
        await callback.message.answer(text, parse_mode="HTML", reply_markup=kb)
    else:
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)


# --- ДУБЛИРОВАНИЕ ПРОДАЖИ ПО ПЛЮСИКУ ---
@router.callback_query(F.data.startswith("dup_"))
async def duplicate_sale_handler(callback: CallbackQuery):
    parts = callback.data.split("_")
    sale_id = int(parts[1])
    source = parts[2]
    param = parts[3]

    res = duplicate_sale_db(sale_id, callback.from_user.id)
    if not res:
        await callback.answer("❌ Не удалось продублировать", show_alert=True)
        return

    profit, new_id = res
    await callback.answer(f"✅ Продублировано! ({profit:+,.0f} ₽)".replace(",", " "), show_alert=False)

    if source == "list":
        callback.data = f"list_{param}"
        await show_sales_list(callback)
    elif source == "card":
        callback.data = f"view_{new_id}_{param}"
        await view_sale_card(callback)


@router.callback_query(F.data.startswith("view_"))
async def view_sale_card(callback: CallbackQuery):
    parts = callback.data.split("_")
    sale_id = int(parts[1])
    back_offset = int(parts[2])

    sale = get_sale_by_id_db(sale_id, callback.from_user.id)
    if not sale:
        await callback.answer("❌ Сделка не найдена", show_alert=True)
        return

    _, name, buy_p, sell_p, extra_p, profit, note, photo_id, created_at = sale
    margin = (profit / sell_p * 100) if sell_p > 0 else 0
    icon = "🟢" if profit >= 0 else "🔴"

    text = (
        f"🧾 <b>Сделка #{sale_id}</b>\n"
        f"🕒 <i>{format_date(created_at)}</i>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>Товар:</b> {escape(name)}\n"
        f"📉 <b>Закупка:</b> {buy_p:,.2f} ₽\n"
        f"🚚 <b>Доп. расходы:</b> {extra_p:,.2f} ₽\n"
        f"📈 <b>Продажа:</b> {sell_p:,.2f} ₽\n"
        f"📝 <b>Заметка:</b> {escape(note)}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"{icon} <b>Прибыль: {profit:+,.2f} ₽</b> ({margin:.1f}%)"
    ).replace(",", " ")

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Повторить сделку", callback_data=f"dup_{sale_id}_card_{back_offset}")],
        [InlineKeyboardButton(text="🗑 Удалить сделку", callback_data=f"del_{sale_id}_{back_offset}")],
        [InlineKeyboardButton(text="🔙 Назад к продажам", callback_data=f"list_{back_offset}")],
    ])

    await callback.message.delete()
    if photo_id:
        await callback.message.answer_photo(photo=photo_id, caption=text, parse_mode="HTML", reply_markup=kb)
    else:
        await callback.message.answer(text, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data.startswith("del_"))
async def delete_sale_handler(callback: CallbackQuery):
    parts = callback.data.split("_")
    sale_id = int(parts[1])
    back_offset = int(parts[2])

    delete_sale_db(sale_id, callback.from_user.id)
    await callback.answer("🗑 Продажа удалена!")

    callback.data = f"list_{back_offset}"
    await show_sales_list(callback)


# --- ПОИСК ---
@router.callback_query(F.data == "search_sale")
async def start_search(callback: CallbackQuery, state: FSMContext):
    await state.set_state(SearchSale.query)
    await callback.message.edit_text(
        "🔍 <b>Поиск по продажам</b>\n\nВведи название товара (или часть слова):",
        parse_mode="HTML",
        reply_markup=cancel_kb(),
    )


@router.message(SearchSale.query)
async def process_search(message: Message, state: FSMContext):
    query = message.text.strip()
    await state.clear()
    sales = get_sales_list_db(message.from_user.id, limit=15, offset=0, search=query)

    if not sales:
        await message.answer(
            f"🤷‍♂️ По запросу «<b>{escape(query)}</b>» ничего не найдено.",
            parse_mode="HTML",
            reply_markup=main_menu_kb(),
        )
        return

    found_sum = sum(row[3] for row in sales)
    found_str = f"{found_sum:+,.0f}".replace(",", " ")

    lines = [
        f"🔍 <b>Результаты по «{escape(query)}»:</b>",
        f"💰 <b>Сумма по найденному: {found_str} ₽</b>\n",
    ]
    buttons = []
    for sale_id, name, sell_p, profit, photo_id, _ in sales:
        cam = "📸 " if photo_id else ""
        badge = format_profit_badge(profit)
        lines.append(f"• {cam}<b>{escape(name)}</b> — {badge}")

        btn_text = f"{cam}{name[:18]} | {profit:+,.0f} ₽".replace(",", " ")
        buttons.append([
            InlineKeyboardButton(text=btn_text, callback_data=f"view_{sale_id}_0"),
            InlineKeyboardButton(text="➕", callback_data=f"dup_{sale_id}_list_0"),
        ])

    buttons.append([InlineKeyboardButton(text="🔙 В главное меню", callback_data="main_menu")])
    await message.answer(
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


# --- СТАТИСТИКА ПО ПЕРИОДАМ ---
@router.callback_query(F.data.startswith("stats_"))
async def show_stats(callback: CallbackQuery):
    period = callback.data.split("_")[1]
    days_map = {
        "today": (0, "За сегодня"),
        "week": (7, "За 7 дней"),
        "month": (30, "За 30 дней"),
        "all": (None, "За всё время"),
    }
    days, title = days_map.get(period, (None, "За всё время"))

    count, revenue, costs, profit = get_stats_db(callback.from_user.id, days=days)
    avg_profit = (profit / count) if count > 0 else 0
    roi = (profit / costs * 100) if costs > 0 else 0

    text = (
        f"📊 <b>Статистика ({title})</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🛒 <b>Количество сделок:</b> {count} шт.\n"
        f"💵 <b>Общий оборот:</b> {revenue:,.2f} ₽\n"
        f"💸 <b>Всего вложено (закуп + доп):</b> {costs:,.2f} ₽\n"
        f"💰 <b>Вся сумма в плюс: {profit:+,.2f} ₽</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📈 <b>Средняя прибыль:</b> {avg_profit:,.2f} ₽\n"
        f"🔥 <b>Окупаемость (ROI):</b> {roi:.1f}%"
    ).replace(",", " ")

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="Сегодня", callback_data="stats_today"),
            InlineKeyboardButton(text="7 дней", callback_data="stats_week"),
        ],
        [
            InlineKeyboardButton(text="30 дней", callback_data="stats_month"),
            InlineKeyboardButton(text="Всё время", callback_data="stats_all"),
        ],
        [InlineKeyboardButton(text="🔙 В главное меню", callback_data="main_menu")],
    ])

    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)


# --- ЭКСПОРТ В EXCEL ---
@router.callback_query(F.data == "export_excel")
async def export_to_excel(callback: CallbackQuery):
    rows = get_all_sales_db(callback.from_user.id)
    if not rows:
        await callback.answer("📭 Нет данных для выгрузки!", show_alert=True)
        return

    await callback.answer("⏳ Формирую Excel-файл...")

    wb = Workbook()
    ws = wb.active
    ws.title = "Продажи"

    headers = ["ID", "Дата и время", "Товар", "Закупка (₽)", "Доп. расходы (₽)", "Продажа (₽)", "Прибыль (₽)", "Заметка"]
    ws.append(headers)

    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)

    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    for row in rows:
        sale_id, created_at, name, buy_p, extra_p, sell_p, profit, note = row
        ws.append([sale_id, format_date(created_at), name, buy_p, extra_p, sell_p, profit, note])

    for col in ws.columns:
        max_len = max(len(str(cell.value or "")) for cell in col)
        ws.column_dimensions[col[0].column_letter].width = max_len + 4

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    filename = f"sales_{datetime.now().strftime('%d_%m_%Y')}.xlsx"
    doc = BufferedInputFile(buf.read(), filename=filename)
    await callback.message.answer_document(
        document=doc,
        caption=f"📥 <b>Выгрузка всех продаж ({len(rows)} шт.)</b>",
        parse_mode="HTML",
    )


# --- ЗАПУСК ---
async def main():
    init_db()
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(router)
    print("Бот запущен!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
