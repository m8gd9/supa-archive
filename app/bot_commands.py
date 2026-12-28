"""Telegram bot commands. Only OWNER_ID / ALLOWED_IDS get answers."""
import asyncio
import html as html_mod
import json

from aiogram import F, types
from aiogram.filters import Command, CommandStart
from aiogram.utils.keyboard import InlineKeyboardBuilder

from .settings import ALLOWED_IDS, PUBLIC_URL
from .collector import Collector, datetime_from_ts
from .db import resolve_chat, list_chats, search_messages, stats, create_token
from .export import build_chat_zip


def guard(fn):
    """Silently ignore anyone but allowed ids."""
    async def wrapped(message: types.Message):
        if message.chat.type != "private" or not message.from_user or message.from_user.id not in ALLOWED_IDS:
            return None
        return await fn(message)
    return wrapped


def esc(s):
    return html_mod.escape(str(s or ""))


def fmt_ts(ts, pattern="%d.%m.%Y %H:%M"):
    if not ts:
        return "—"
    return datetime_from_ts(int(ts)).strftime(pattern)


def chat_label(row):
    t = row["type"] or "?"
    icon = {"private": "👤", "group": "👥", "channel": "📢"}.get(t, "💬")
    title = (row["title"] or "").strip() or f"[{row['chat_key']}"
    uname = ("@" + row["username"]) if row.get("username") else ""
    label = f"{icon} {title}{' ' + uname if uname else ''}"
    meta = f"    {row['msg_count']} сообщ., до {fmt_ts(row['last_ts'], '%d.%m')}"
    return f"{label}\n{meta}  key: {row['chat_key']}"


async def _send_chat_list(target, limit=100):
    rows = list_chats(limit)
    if not rows:
        await target.answer(
            "Пока пусто. Сначала /login — бот сам начнёт архивировать все чаты (первый раз займёт время).")
        return
    parts = [chat_label(r) for r in rows]
    body = "\n\n".join(parts)
    if len(body) > 3500:
        body = body[:3500] + "\n…(обрезано, точное число — /stats)"
    await target.answer(esc(body))


async def _send_webapp_link(bot, chat_id):
    token = create_token("web", ttl_sec=900)
    url = f"{PUBLIC_URL}/auth/{token}"
    await bot.send_message(chat_id, (
        "🔐 Ссылка на WebApp-архив (действует 15 минут):\n\n"
        f"<code>{url}</code>\n\n"
        "Открой её в обычном браузере (не в Telegram), чтобы зайти."))


async def _resolve_and_send(target, query):
    row = resolve_chat(query)
    if not row:
        await target.send_message(
            target.id if hasattr(target, "id") else target,
            f"Чат по «{query}» не найден. Точный список: /chats\n"
            "Можно искать по юзернейму (без @), названию чата или ID.")
        return False
    uname = ("@" + row["username"]) if row.get("username") else ""
    title = esc(row["title"] or "") or f"<code>{row['chat_key']}</code>"
    text = (f"💬 {title}{' ' + uname if uname else ''}\n"
            f"Тип: {row['type']}, участников: {row.get('member_count') or 0:,}\n"
            f"Сообщений сохранено: {row['msg_count']:,}\n"
            f"Последнее сообщение: {fmt_ts(row['last_ts'], '%d.%m.%Y %H:%M')}\n\n"
            "Экспорт: <code>/export</code> + ключ или имя этого чата")
    await target.send_message(target.id if hasattr(target, "id") else target, text)
    return True


def register(dp, collector: Collector):

    @dp.message(CommandStart())
    @guard
    async def cmd_start(message: types.Message):
        kb = InlineKeyboardBuilder()
        kb.button(text="📋 Мои чаты", callback_data="btn_chats")
        kb.button(text="💾 Экспорт", callback_data="btn_export")
        kb.button(text="🔍 Поиск по истории", callback_data="btn_search")
        kb.adjust(2, 2)
        st = stats()
        await message.answer(
            "Привет! Это твой личный <b>архив переписок</b>. 🗂\n\n"
            f"Сохранено: {st['messages']:,} сообщений в {st['chats']} чатах\n"
            "Файлов медиа: скачиваются отдельно при первом просмотре архива…\n\n"
            "Вход — /login. Статус архива — /status. Не отправляй коды или пароли в чат.",
            reply_markup=kb.as_markup(), parse_mode="HTML")

    @dp.message(Command("login", "code", "pass"))
    @guard
    async def cmd_login(message: types.Message):
        if collector.authed:
            return await message.answer("Аккаунт уже подключён. Проверь /status.")
        await message.answer("В каталоге проекта выполни <code>sh login.sh</code>.\n"
                             "Номер, код и пароль 2FA вводи только там. После входа проверь /status.")

    @dp.message(F.text.startswith("/logout"))
    @guard
    async def cmd_logout(message: types.Message):
        await collector.disconnect()
        await message.answer("❌ Сессия удалена. Архив (БД и файлы) остался на сервере.\n"
                             "Чтобы войти заново — /login.")

    @dp.message(F.text.startswith("/status"))
    @guard
    async def cmd_status(message: types.Message):
        st = stats()
        lines = [f"Статус: {'✅ авторизован' if collector.authed else '⏳ нужен вход — см. /login'}"]
        if collector.authed and collector.phone_mask:
            lines.append(f"Аккаунт: {collector.phone_mask}")
        if collector._sync_running:
            lines.append("🔄 Сейчас идёт первичная синхронизация (может занять время)")
        lines += [f"Сообщений всего: {st['messages']:,}",
                  f"Чатов в архиве: {st['chats']}",
                  f"Сообщений с медиа: {st['media_msgs']:,}"]
        if st["oldest"]:
            lines.append(f"Самое старое: {fmt_ts(st['oldest'], '%d.%m.%Y')}")
        if st["newest"]:
            lines.append(f"Самое новое: {fmt_ts(st['newest'], '%d.%m.%Y %H:%M')}")
        await message.answer("\n".join(lines), parse_mode="HTML")

    @dp.message(F.text.startswith("/sync"))
    @guard
    async def cmd_sync(message: types.Message):
        if not collector.authed:
            await message.answer("Сначала /login.")
            return
        if collector._sync_running:
            await message.answer("Синхронизация уже идёт, жди 🙂")
            return
        asyncio.create_task(collector.run_sync(force="--force" in message.text))
        await message.answer("🔄 Запустил догрузку истории. Отчёты появятся в логах контейнера.")

    @dp.message(F.text.startswith("/chats"))
    @guard
    async def cmd_chats(message: types.Message):
        parts = message.text.split(maxsplit=1)
        if len(parts) > 1 and resolve_chat(parts[1]):
            await _resolve_and_send(message, parts[1])
            return
        await _send_chat_list(message)

    @dp.message(F.text.startswith("/search"))
    @guard
    async def cmd_search(message: types.Message):
        parts = message.text.split(maxsplit=1)
        if len(parts) < 2:
            await message.answer("Формат: <code>/search слово</code> (по всем чатам)", parse_mode="HTML")
            return
        q = parts[1]
        rows = search_messages(q, limit=40)
        if not rows:
            await message.answer(f"По «{esc(q)}» ничего не найдено.")
            return
        body_lines = []
        total_len = 0
        for r in rows:
            chat = f"[{(r['title'] or r['chat_key']).strip()[:30]}]"
            stamp = fmt_ts(r["date_ts"], "%d.%m.%Y %H:%M")
            snippet = (r["text"] or "").replace("\n", " ")[:120] or "[медиа/пусто]"
            line = f"{stamp} {esc(chat)}\n{esc(snippet)}"
            body_lines.append(line)
            total_len += len(line) + 2
            if total_len > 3500:
                break
        await message.answer(f"🔍 Найдено по «{esc(q)}» (показываю первые):\n\n" + "\n\n".join(body_lines),
                             parse_mode="HTML")

    @dp.message(F.text.startswith("/webapp"))
    @guard
    async def cmd_webapp(message: types.Message):
        await _send_webapp_link(message.bot, message.chat_id)

    @dp.message(F.text.startswith("/export"))
    @guard
    async def cmd_export(message: types.Message):
        parts = message.text.split(maxsplit=1)[1:] if len(message.text.split()) > 1 else []
        no_media = "--no-media" in parts
        json_only = "--json" in parts
        days = None
        chat_tokens = [p for p in parts if not p.startswith("--")]
        for p in parts:
            if p.startswith("--days="):
                try:
                    days = int(p.split("=", 1)[1])
                except ValueError:
                    await message.answer("Формат: --days=30", parse_mode="HTML")
                    return
            elif p == "--days":
                pass
        if not chat_tokens:
            await message.answer(
                "Формат: <code>/export чат</code> [--days=N] [--no-media]\n"
                "Чат можно указать ключом (см /chats) или юзернеймом/названием.", parse_mode="HTML")
            return
        row = resolve_chat(" ".join(chat_tokens))
        if not row:
            await message.answer(f"Чат «{' '.join(chat_tokens)}» не найден. Точный список: /chats",
                                 parse_mode="HTML")
            return
        chat_key = row["chat_key"]
        title = (row["title"] or "").strip() or chat_key
        await message.answer(f"📦 Пакую «{esc(title)}»…", parse_mode="HTML")
        try:
            zip_path, size = await asyncio.to_thread(
                build_chat_zip, chat_key, days=days, include_media=not no_media)
        except Exception as e:
            await message.answer(f"Не удалось паковать ({type(e).__name__})")
            return
        MAX = 19_000_000
        if size < MAX:
            from aiogram.types import FSInputFile
            caption = (f"💾 Экспорт чата «{esc(title)}»\n"
                       f"Файл: {size/1024:.0f} КБ, архив: messages.txt + messages.html"
                       + (", медиа внутри" if not no_media else ", без медиа"))
            await message.answer_document(FSInputFile(zip_path), caption=caption, parse_mode="HTML")
        else:
            payload = json.dumps({"chat_key": chat_key, "days": days, "no_media": no_media})
            token = create_token("dl", payload=payload, ttl_sec=6 * 3600)
            url = f"{PUBLIC_URL}/dl/{token}"
            await message.answer(
                f"Файл слишком большой ({size/1024/1000:.1f} МБ) для Telegram.\n\n"
                "Ссылка на скачивание (действует 6 часов, одноразовая):\n"
                f"<code>{url}</code>\n\nОткрой в браузере.", parse_mode="HTML")

    @dp.callback_query(F.data.in_({"btn_chats", "btn_export", "btn_search", "btn_webapp"}))
    async def on_button(cq: types.CallbackQuery):
        await cq.answer()
        if cq.from_user.id not in ALLOWED_IDS or not cq.message or cq.message.chat.type != "private":
            return
        if cq.data == "btn_chats":
            await _send_chat_list(cq.message)
        elif cq.data == "btn_webapp":
            await _send_webapp_link(cq.bot, cq.message.chat.id)
        elif cq.data == "btn_export":
            await cq.message.answer(
                "💾 Экспорт: пришли <code>/export чат</code>\n"
                "Ключи чатов можно посмотреть командой /chats.\n"
                "Пример: <code>/export @durov --days=30 --no-media</code>", parse_mode="HTML")
        else:
            await cq.message.answer(
                "🔍 Поиск по истории всех сохранённых чатов:\n<code>/search слово</code>", parse_mode="HTML")

    @dp.message()
    async def fallback(message: types.Message):
        if message.from_user and message.from_user.id in ALLOWED_IDS:
            await message.answer("Здесь не так много комманд 🙂 Напиши /help", parse_mode="HTML")
