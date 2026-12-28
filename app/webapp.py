"""FastAPI web-app (the WebApp opened by /webapp). Cookie-auth via sessions table."""
import json
import mimetypes
import re
from urllib.parse import unquote
from pathlib import Path

from fastapi import FastAPI, Request, HTTPException, Cookie
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse, Response
from starlette.responses import FileResponse

from .settings import MEDIA_DIR, OUT_DIR, PUBLIC_URL
from .db import resolve_chat, list_chats, get_messages, search_messages, stats, create_token, check_token
from .export import build_chat_zip

INDEX_PATH = Path(__file__).resolve().parent.parent / "static" / "index.html"
SAFE_CHAT_RE = re.compile(r"^[a-zA-Z0-9\-_.]{1,64}$")


def create_app() -> FastAPI:
    app = FastAPI(title="tg-archiver", docs_url=None, redoc_url=None)

    try:
        INDEX_HTML = INDEX_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        INDEX_HTML = "<!doctype html><title>tg-archiver</title>"

    @app.middleware("http")
    async def auth_guard(request: Request, call_next):
        path = request.url.path
        public = (path == "/api/config" or path == "/" or path.startswith("/auth/")
                  or path.startswith("/dl/") or not path.startswith(("/api/", "/media/")))
        if public:
            return await call_next(request)
        token = request.cookies.get("tgarch_sess")
        sess = check_token(token, kind="web")
        if not sess:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)

    @app.get("/api/config")
    async def cfg():
        return {"ok": True, "public_url": PUBLIC_URL}

    @app.get("/")
    @app.get("/{path:path}")
    async def spa(path: str = ""):
        if path.startswith(("api/", "media/", "auth/", "dl/")):
            raise HTTPException(404, "not found")
        return Response(content=INDEX_HTML, media_type="text/html; charset=utf-8")

    @app.get("/auth/{token}")
    async def auth(token: str):
        sess = check_token(token, kind="web", consume=True)
        if not sess:
            return Response("<!doctype html><meta charset='utf-8'><body style='font-family:sans-serif;padding:20px'>"
                            "<h1>Ссылка истекла или уже использована</h1>"
                            "<p>Запроси новую по команде /webapp в боте.</p></body>",
                            media_type="text/html; charset=utf-8")
        new = create_token("web", ttl_sec=7 * 86400)
        resp = RedirectResponse("/", status_code=302)
        resp.set_cookie("tgarch_sess", new, max_age=7 * 86400, httponly=True, samesite="lax")
        return resp

    @app.get("/api/chats")
    async def chats(limit: int = 500):
        rows = list_chats(min(limit, 1000))
        for r in rows:
            r["title"] = (r.get("title") or "").strip() or f"[{r['chat_key']}"
        return {"chats": rows}

    @app.get("/api/messages")
    async def messages(chat: str, limit: int = 100, before_id: int | None = None):
        row = resolve_chat(chat)
        if not row:
            raise HTTPException(404, "chat not found")
        rows = get_messages(row["chat_key"], min(limit, 500), before_id)
        out = []
        for r in rows:
            mp = r.get("media_path") or ""
            out.append({**r, "media_url": f"/media/{mp}" if mp else None})
        return {"chat": row, "messages": out}

    @app.get("/api/search")
    async def search(q: str = "", limit: int = 30):
        rows = search_messages(q, limit=min(limit, 100))
        for r in rows:
            r["title"] = (r.get("title") or "").strip() or f"[{r['chat_key']}"
        return {"results": rows}

    @app.get("/api/export/{chat_key}")
    async def api_export(chat_key: str, days: int | None = None, no_media: int = 0):
        if not SAFE_CHAT_RE.match(chat_key):
            raise HTTPException(403, "bad chat key")
        row = resolve_chat(chat_key)
        if not row:
            raise HTTPException(404, "chat not found")
        path, size = await _build_zip_thread(row["chat_key"], days=days, include_media=not no_media)
        return StreamingResponse(_stream_zip(path), media_type="application/zip",
                                 headers={"Content-Disposition": f'attachment; filename="{Path(path).name}"'})

    async def _build_zip_thread(key: str, days=None, include_media=True):
        import asyncio
        from .db import get_messages as gm  # noqa
        return await asyncio.to_thread(build_chat_zip, key, days=days, include_media=include_media)

    def _stream_zip(path: Path):
        f = open(path, "rb")
        try:
            while chunk := f.read(1 << 20):
                yield chunk
        finally:
            f.close()
            try:
                path.unlink()
            except OSError:
                pass

    @app.get("/dl/{token}")
    async def download(token: str):
        sess = check_token(token, kind="dl", consume=True)
        if not sess:
            return Response("Ссылка истекла или уже использована. Запроси новую: /export <чат>",
                            status_code=403, media_type="text/plain; charset=utf-8")
        try:
            payload = json.loads(sess.get("payload") or "{}")
        except Exception:
            payload = {}
        key = payload.get("chat_key")
        days = payload.get("days")
        no_media = bool(payload.get("no_media"))
        if not key or not SAFE_CHAT_RE.match(key):
            return Response("Экспорт не настроен", status_code=400)
        path, size = await _build_zip_thread(key, days=days, include_media=not no_media)
        return StreamingResponse(_stream_zip(path), media_type="application/zip",
                                 headers={"Content-Disposition": f'attachment; filename="{Path(path).name}"'})

    @app.get("/media/{chat_key}/{rest:path}")
    async def media(chat_key: str, rest: str):
        if not SAFE_CHAT_RE.match(chat_key):
            raise HTTPException(403, "bad chat key")
        base = MEDIA_DIR / chat_key
        try:
            p = (base / unquote(rest)).resolve()
            p.relative_to(base.resolve())
        except Exception:
            raise HTTPException(403, "path denied")
        if not p.is_file():
            raise HTTPException(404, "file not found")
        mt = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        return FileResponse(p, media_type=mt)

    @app.get("/api/stats")
    async def st():
        return stats()

    return app
