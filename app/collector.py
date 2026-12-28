"""Telethon collector: archive everything the logged-in account sees."""
import asyncio
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from telethon import TelegramClient, events, types
from telethon.errors import FloodWaitError

from .settings import API_ID, API_HASH, PROXY_URL, SESSION_FILE, MEDIA_DIR, BACKFILL_MAX_PER_CHAT, OWNER_ID
from .db import (upsert_chat, bump_message, count_messages, max_ts, save_message_row,
                 set_media_path, get_media_path, add_links)

log = logging.getLogger("collector")

URL_RE = re.compile(r"https?://[^\s<>\"\'`]{5,}")
MEDIA_EXT = {"photo": ".jpg", "document_image": ".jpg", "video": ".mp4", "video_note": ".mp4",
             "voice": ".ogg", "audio": ".mp3", "sticker": ".webp", "gif": ".mp4"}


def _mask(phone):
    d = re.sub(r"\D", "", phone or "")
    return "+***" + d[-3:] if len(d) >= 4 else "***"


def _ts(dt):
    return int(dt.timestamp()) if dt else 0


def datetime_from_ts(ts, tzname="Europe/Moscow"):
    try:
        tz = ZoneInfo(tzname)
    except Exception:
        tz = timezone.utc
    return datetime.fromtimestamp(ts, tz) if ts else datetime.now(tz)


def chat_key(entity):
    if entity is None:
        return None
    cls = type(entity)
    uid = getattr(entity, "id", 0) or 0
    if cls is types.User:
        return "s0" if uid == 0 else f"p{uid}"
    if cls in (types.Chat, types.Channel):
        return f"c{uid}"
    peer = getattr(entity, "peer_id", None)
    if isinstance(peer, types.PeerUser):
        return "s0" if peer.user_id == 0 else f"p{peer.user_id}"
    if isinstance(peer, (types.PeerChat, types.PeerChannel)):
        return f"c{peer.channel_id}"
    return None


def chat_key_from_msg(m):
    k = chat_key(getattr(m, "chat", None))
    if k:
        return k
    peer = getattr(m, "peer_id", None)
    if isinstance(peer, types.PeerUser):
        return "s0" if peer.user_id == 0 else f"p{peer.user_id}"
    if isinstance(peer, (types.PeerChat, types.PeerChannel)):
        return f"c{peer.channel_id}"
    return None


def type_name(entity):
    cls = type(entity)
    if cls is types.User:
        return "private"
    if cls is types.Chat:
        return "group"
    if cls is types.Channel:
        return "channel"
    return ""


def media_kind(m):
    for attr, kind in (("photo", "photo"), ("video", "video"), ("voice", "voice"),
                       ("audio", "audio"), ("gif", "gif"), ("sticker", "sticker")):
        if getattr(m, attr, None) is not None:
            return kind
    fi = getattr(m, "file", None)
    if fi is not None:
        name = (getattr(fi, "name", "") or "").lower()
        mime = (getattr(fi, "mime_type", "") or "").lower()
        if any(x in name for x in (".jpg", ".jpeg", ".png", ".webp")) or "image/" in mime:
            return "document_image"
        if name.endswith(".mp4") or "video/" in mime:
            return "video"
        if name.endswith(".webm"):
            return "gif"
        if name.endswith((".ogg", ".oga", ".opus")) or "audio/ogg" in mime:
            return "voice"
        if name.endswith((".mp3", ".m4a", ".aac")) or "audio/" in mime:
            return "audio"
        return "file"
    return None


def media_ext(kind, m):
    fi = getattr(m, "file", None)
    if kind == "file" and fi is not None and fi.name:
        name = re.sub(r"[^\w.\-()]", "_", fi.name.strip())
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext and len(ext) <= 5:
            return "." + ext
    return MEDIA_EXT.get(kind or "", ".bin")


def _safe_name(name):
    return re.sub(r"[^\w.\-()]", "_", (name or "").strip()) or ""


class Collector:

    def __init__(self):
        self.client = None
        self.authed = False
        self.phone_mask = ""
        self._names_cache = {}
        self._dl_sem = asyncio.Semaphore(3)
        self._sync_running = False
        self._me_uid = 0

    # ---------- connection ----------

    async def _new_client(self):
        c = TelegramClient(str(SESSION_FILE), API_ID, API_HASH, proxy=PROXY_URL or None)
        await c.connect()
        return c

    async def connect(self):
        if self.client is not None and self.authed:
            return self.client
        client = None
        try:
            client = await self._new_client()
            me = await client.get_me() if await client.is_user_authorized() else None
            if me and not me.bot and me.id == OWNER_ID:
                self.authed, self.client, self._me_uid = True, client, me.id or 0
                self.phone_mask = _mask(getattr(me, "phone", None))
                return client
        except Exception:
            log.exception("connect failed")
        finally:
            if client is not None and client is not self.client:
                await client.disconnect()
        return None

    async def disconnect(self):
        if self.client:
            try:
                await self.client.disconnect()
            except Exception:
                pass
        self.client = None
        self.authed = False
        self._me_uid = 0
        try:
            SESSION_FILE.replace(SESSION_FILE.with_suffix(".session.bak"))
        except FileNotFoundError:
            pass

    # ---------- runtime ----------

    async def start(self):
        if not self.authed:
            log.info("not authorized; waiting for /login")
            return
        await self.connect()
        c = self.client
        if not c:
            return

        @c.on(events.NewMessage)
        async def _on_new(ev):
            try:
                await self.store_message(ev.message)
            except Exception:
                log.error("store_message failed", exc_info=True)

        @c.on(events.ChatAction)
        async def _on_title(ev):
            if not ev.new_title:
                return
            ent = await ev.get_chat()
            if ent and getattr(ent, "title", None):
                upsert_chat(chat_key(ent), type_=type_name(ent), title=ent.title)

        log.info("collector running (phone=%s)", self.phone_mask or "-")

    async def run_sync(self, force=False):
        if self._sync_running or not self.authed:
            return
        self._sync_running = True
        try:
            await self._backfill(force=force)
        finally:
            self._sync_running = False

    async def _backfill(self, force):
        c = self.client
        log.info("=== backfill start (force=%s) ===", force)
        total_new = 0
        try:
            dialogs = await c.get_dialogs()
        except Exception as e:
            log.exception("get_dialogs failed: %s", type(e).__name__)
            return
        for d in dialogs:
            ent = d.entity
            key = chat_key(ent)
            if not key or key == "s0":
                continue
            ent_title = getattr(ent, "title", None) or ""
            if isinstance(ent, types.User):
                first = (getattr(ent, "first_name", "") or "").strip()
                last = (getattr(ent, "last_name", "") or "").strip()
                uname = getattr(ent, "username", None)
                ent_title = ("@" + uname) if uname else f"{first} {last}".strip()
            upsert_chat(key, type_=type_name(ent), title=ent_title,
                        username=getattr(ent, "username", None) or "",
                        member_count=getattr(d, "participants_count", None) or 0)
            existing = count_messages(key)
            if existing and not force:
                continue
            cutoff = max_ts(key) if existing else 0
            log.info("backfill %s [%s]: existing=%d", ent_title or key, type_name(ent), existing)
            fetched = 0
            try:
                async for m in c.iter_messages(ent, limit=BACKFILL_MAX_PER_CHAT):
                    if not self.authed or (cutoff and _ts(m.date) < cutoff):
                        break
                    if await self.store_message(m):
                        total_new += 1
                    fetched += 1
                    if fetched % 200 == 0:
                        await asyncio.sleep(0.3)
            except FloodWaitError as e:
                log.warning("flood wait %s for %ds", ent_title or key, e.seconds)
                break
            except Exception as e:
                log.error("backfill failed for %s: %s", ent_title or key, type(e).__name__, exc_info=True)
        log.info("=== backfill done: +%d new messages ===", total_new)

    # ---------- message ingestion ----------

    async def store_message(self, m):
        key = chat_key_from_msg(m)
        if not key:
            return False
        ts = _ts(getattr(m, "date", None))
        ent = getattr(m, "chat", None)
        if ent and type_name(ent):
            title = getattr(ent, "title", None) or ""
            username = getattr(ent, "username", None) or ""
            members = 0
            if key == "s0":
                pass
            elif isinstance(ent, types.User):
                first = (getattr(ent, "first_name", "") or "").strip()
                last = (getattr(ent, "last_name", "") or "").strip()
                uname = getattr(ent, "username", None)
                title = ("@" + uname) if uname else f"{first} {last}".strip()
            upsert_chat(key, type_=type_name(ent), title=title, username=username, member_count=members)

        sender_id, sender_name = await self._sender_info(m)
        peer = getattr(m, "sender", None)
        is_from_me = int(bool(isinstance(peer, types.PeerUser) and peer.user_id == self._me_uid))

        text = (m.raw_text or "").strip()
        kind = media_kind(m)
        inserted = save_message_row(key, m.id, ts, sender_id, sender_name, is_from_me, text, kind, None)
        if inserted:
            bump_message(key, ts)
            add_links(URL_RE.findall(text), key, ts)
        if kind and (inserted or get_media_path(key, m.id) is None):
            asyncio.create_task(self._download_media(m, key))
        return inserted

    async def _sender_info(self, m):
        sender = getattr(m, "sender", None)
        if not isinstance(sender, types.PeerUser):
            ch = getattr(sender, "channel_id", None) or getattr(sender, "chat_id", None) or "?"
            return str(ch), None
        uid = sender.user_id
        if uid == 0:
            return "s0", None
        cached = self._names_cache.get(uid)
        if not cached:
            try:
                u = await self.client.get_entity(types.User(id=uid))
                first = (getattr(u, "first_name", "") or "").strip()
                last = (getattr(u, "last_name", "") or "").strip()
                uname = getattr(u, "username", None)
                cached = "@@" + uname if uname else f"{first} {last}".strip() or f"user{uid}"
            except Exception:
                cached = f"user{uid}"
            self._names_cache[uid] = cached
        return str(uid), cached

    async def _download_media(self, m, key):
        if not self.client or getattr(m, "file", None) is None:
            return
        ts = _ts(getattr(m, "date", None))
        dname = datetime_from_ts(ts).strftime("%Y-%m-%d")
        ext = media_ext(media_kind(m), m)
        base = f"{m.id}{ext}"
        if media_kind(m) == "file":
            safe = _safe_name(getattr(getattr(m, "file", None), "name", None))
            base = f"{m.id}_{safe[:60]}{ext}"
        dest_dir = MEDIA_DIR / key / dname
        dest = dest_dir / base
        try:
            async with self._dl_sem:
                out = await self.client.download_media(m, file=str(dest))
                if not out and not dest.exists():
                    log.warning("media download failed msg %s", m.id)
                    return
                rel = f"{key}/{dname}/{base}"
                set_media_path(key, m.id, rel)
                log.info("saved media %s -> %s", rel, "ok")
        except Exception as e:
            log.error("media download failed msg %s: %s", m.id, type(e).__name__)
