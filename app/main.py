import asyncio
import logging
import signal

import uvicorn
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties

from .settings import BOT_TOKEN, PROXY_URL, WEB_PORT, WEB_HOST
from .db import init_schema, stats
from .collector import Collector
from .bot_commands import register as register_bot
from .webapp import create_app

log = logging.getLogger("main")


def build_bot() -> Bot:
    session = None
    if PROXY_URL:
        try:
            from aiogram.client.session.aiohttp import AiohttpSession
            session = AiohttpSession(proxy=PROXY_URL)
            log.info("bot session with proxy enabled")
        except Exception as e:
            log.warning("proxy not supported by aiogram session (%s), going direct", type(e).__name__)
    return Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode="HTML"), session=session)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    init_schema()

    collector = Collector()
    bot = build_bot()
    dp = Dispatcher()
    register_bot(dp, collector)

    # Diagnostic: print the real reason if getUpdates/polling dies silently
    try:
        me = await bot.get_me()
        log.info("bot identity ok: @%s (id=%d)", me.username, me.id)
    except Exception as e:
        log.error("BOT ME FAILED: %s", type(e).__name__)

    app = create_app()
    server = uvicorn.Server(uvicorn.Config(app, host=WEB_HOST, port=WEB_PORT, log_level="info", access_log=False))

    await collector.connect()
    asyncio.create_task(collector.start())
    if collector.authed:
        st = stats()
        log.info("authed as %s; messages=%d chats=%d", collector.phone_mask or "-", st["messages"], st["chats"])
        if not st["messages"]:
            asyncio.create_task(collector.run_sync())
    else:
        log.info("not authorized — waiting for /login")

    polling = asyncio.create_task(dp.start_polling(bot), name="polling")
    web = asyncio.create_task(server.serve(), name="web")

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, lambda: setattr(server, "should_exit", True))
        except NotImplementedError:
            pass

    results = await asyncio.gather(web, polling, return_exceptions=True)
    for name, r in zip(("web", "polling"), results):
        if isinstance(r, BaseException):
            log.error("task %s failed: %r", name, r)
        else:
            log.info("task %s finished without exception", name)


if __name__ == "__main__":
    asyncio.run(main())
