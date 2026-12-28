"""Zip export builder (bot /export and web-app download)."""
import html as html_mod
import json
import time
import uuid
import zipfile
from pathlib import Path

from .settings import MEDIA_DIR, OUT_DIR, TMP_DIR
from .collector import datetime_from_ts


def build_chat_zip(chat_key: str, days: int | None = None, include_media: bool = True) -> tuple[str, int]:
    from .db import connect
    with connect() as c:
        chat_row = c.execute("SELECT title FROM chats WHERE chat_key=?", (chat_key,)).fetchone()
        rows = [dict(r) for r in c.execute(
            "SELECT msg_id,date_ts,is_from_me,sender_name,text,media_path FROM messages "
            "WHERE chat_key=? ORDER BY date_ts ASC", (chat_key,))]

    now_ts = int(time.time())
    cutoff_ts = now_ts - days * 86400 if days is not None and days > 0 else None
    out_rows = [r for r in rows if not cutoff_ts or r["date_ts"] >= cutoff_ts]

    lines, html_rows = [], []
    media_paths, seen_media = [], set()
    n_media = 0
    for r in out_rows:
        dt = datetime_from_ts(r["date_ts"])
        who = "Ты" if r["is_from_me"] else (r["sender_name"] or "???")
        stamp = f"[{dt.strftime('%d.%m.%Y %H:%M')}] {who}"
        text = (r["text"] or "").replace("\n", " ")[:200]
        lines.append(f"{stamp}: {text}")
        html_rows.append(
            f'<tr><td class="t">{stamp}</td>'
            f'<td class="m">{html_mod.escape(text) or "&nbsp;"}</td></tr>')
        mp = r.get("media_path") or ""
        if include_media and mp and mp not in seen_media:
            abs_p = MEDIA_DIR / mp
            if abs_p.is_file():
                seen_media.add(mp)
                media_paths.append(abs_p)
                n_media += 1

    meta = {"chat_key": chat_key, "exported_at_unix": now_ts,
            "messages_in_export": len(out_rows), "media_files": n_media}
    zip_name = f"exp_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}.zip"
    zip_path = OUT_DIR / zip_name

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
        zf.writestr("messages.txt", "\n".join(lines).encode("utf-8"))
        doc = ("<!doctype html><html><head><meta charset='utf-8'>"
               "<title>Архив чата</title>"
               "<style>body{font-family:sans-serif;margin:20px}"
               "table{border-collapse:collapse;width:100%}.t{white-space:nowrap;padding:3px 6px;color:#666}"
               ".m{padding:3px 6px;word-break:break-word;border-bottom:1px solid #ddd}</style>"
               "</head><body><h1>Экспорт</h1>"
               f"<p>Сообщений в архиве: {len(out_rows)}, файлов: {n_media}</p>"
               "<table>" + "".join(html_rows) + "</table></body></html>")
        zf.writestr("messages.html", doc.encode("utf-8"))
        for abs_p in media_paths:
            zf.write(abs_p, arcname=abs_p.relative_to(MEDIA_DIR))

    return str(zip_path), zip_path.stat().st_size


def cleanup_stale(max_age_sec: int = 6 * 3600):
    cutoff = time.time() - max_age_sec
    for base in (OUT_DIR, TMP_DIR):
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if p.is_file() and p.stat().st_mtime < cutoff:
                try:
                    p.unlink()
                except OSError:
                    pass
