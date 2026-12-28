# supa-archive (tg-archiver)

personal telegram archiver: the bot collects messages, links and media from the account's chats,
stores them in sqlite and exposes them via a web interface and export.

## running

```bash
cp .env.example .env   # fill in BOT_TOKEN, OWNER_ID, API_ID, API_HASH
docker compose up -d --build
```

for local runs without docker:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
set -a && . ./.env && set +a
python -m app.main
```

the server listens on `BIND_HOST:PORT` (default `127.0.0.1:8092`). expose it through an https
reverse proxy; `PUBLIC_URL` must match the public address.

## usage

only `OWNER_ID` and `ALLOWED_IDS` get responses.

1. `/login +790...` — request a code; `/code NNNNN`; for 2fa — `/pass password`.
2. new messages are collected automatically; history is backfilled with `/sync [--force]`.
3. commands: `/chats`, `/chat <name|id>`, `/search <text>`, `/export <chat> [days=N|--no-media|--json]`,
   `/webapp`, `/status`, `/logout`.

interactive telethon login is performed in the terminal: `sh login.sh`.

## webapp

the `/webapp` command issues a one-time login link. open the link in a browser.
`PUBLIC_URL` defaults to `http://127.0.0.1:8092`.

## storage

- `DATA_DIR/archive.db` — sqlite
- `DATA_DIR/media/` — media files
- `DATA_DIR/out/` — temporary exports
- `DATA_DIR/account.session` — telethon session (do not commit)

## security

- `.env`, `data/`, the session, database and media are not included in the repository.
- api credentials are obtained from https://my.telegram.org/apps and belong to the archive owner.
- the bot only sees chats of the account it is logged in with.
