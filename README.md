# supa-archive (tg-archiver)

Личный архиватор Telegram: бот собирает сообщения, ссылки и медиа из чатов аккаунта,
складывает их в SQLite и отдаёт через веб-интерфейс и экспорт.

## Запуск

```bash
cp .env.example .env   # заполнить BOT_TOKEN, OWNER_ID, API_ID, API_HASH
docker compose up -d --build
```

Для локального запуска без Docker:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
set -a && . ./.env && set +a
python -m app.main
```

Сервер слушает `BIND_HOST:PORT` (по умолчанию `127.0.0.1:8092`). Наружу его публикует
reverse proxy с HTTPS; `PUBLIC_URL` должен совпадать с публичным адресом.

## Использование

Отвечает только `OWNER_ID` и `ALLOWED_IDS`.

1. `/login +790...` — запрос кода; `/code NNNNN`; при 2FA — `/pass пароль`.
2. Новые сообщения собираются автоматически; история подтягивается `/sync [--force]`.
3. Команды: `/chats`, `/chat <имя|id>`, `/search <текст>`, `/export <чат> [days=N|--no-media|--json]`,
   `/webapp`, `/status`, `/logout`.

Интерактивный вход через Telethon выполняется в терминале: `sh login.sh`.

## WebApp

Команда `/webapp` выдаёт одноразовую ссылку на вход. Открывать ссылку нужно в браузере.
`PUBLIC_URL` по умолчанию `http://127.0.0.1:8092`.

## Хранилище

- `DATA_DIR/archive.db` — SQLite
- `DATA_DIR/media/` — медиа
- `DATA_DIR/out/` — временные экспорты
- `DATA_DIR/account.session` — сессия Telethon (не коммитить)

## Безопасность

- `.env`, `data/`, сессия, база и медиа в репозиторий не входят.
- API-креды берутся на https://my.telegram.org/apps и принадлежат владельцу архива.
- Бот видит только чаты аккаунта, под которым выполнен вход.
