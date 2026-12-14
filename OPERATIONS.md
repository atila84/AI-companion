# Operations guide

Running the app for real users. Local development is in `USAGE.md`.

## Before you launch (nothing here is optional)

1. `APP_ENV=production` in `backend/.env`. The server then **refuses to start** with a development shortcut still on
   (insecure cookies, `dev_stub` age verification or billing, console email, non-HTTPS origins, billing without a
   webhook secret) and lists every problem.
2. Serve everything over HTTPS behind a reverse proxy (Caddy or nginx). Set `AUTH_COOKIE_SECURE=true`,
   `CORS_ALLOW_ORIGINS=["https://your.app"]`, `FRONTEND_BASE_URL=https://your.app`.
3. Real **age verification** vendor (`AGE_VERIFICATION_PROVIDER`): with `none` the 18+ tier stays closed. `dev_stub` is refused in production.
4. Real **payment processor** and a high-risk merchant account (`S4.1.1`), `BILLING_WEBHOOK_SECRET`, `BILLING_DESCRIPTOR`.
5. Real **email** (`EMAIL_BACKEND=smtp`, `SMTP_*`, `EMAIL_FROM`): receipts and password resets depend on it.
6. **Legal review** of the disclosures (`services/safety/DISCLOSURES.md`), the crisis protocol, prices and limits (all placeholders).
7. Legal review of the Terms and Privacy drafts (`backend/src/legal/`; acceptance is recorded, S6.5.1).

## Deploy

`docker compose up -d` (see `docker-compose.yml`); the backend image is `backend/Dockerfile` and runs `alembic upgrade head`
on start. Postgres must not be reachable from the internet. Keep the frontend build behind the same proxy.

## Secrets and keys

- `MESSAGE_ENCRYPTION_KEYS`: **losing it makes every stored chat unreadable.** Back it up separately from the database.
  To rotate, put the new key first and keep the old ones (comma separated); old rows are not re-encrypted.
- `BILLING_WEBHOOK_SECRET`, `SMTP_PASSWORD`, API keys: environment only, never in git.

## Scheduled jobs (cron, every few minutes)

```
cd backend && PYTHONPATH=. python ../scripts/billing_sweep.py   # expire lapsed subscriptions, retry cancellations, resend receipts
```

## Reports

- Per-user cost: `PYTHONPATH=. python ../scripts/usage_report.py 2026-11-01 2026-12-01`
- Shared characters, and reports waiting for review (check daily once sharing is live): `PYTHONPATH=. python ../scripts/share_report.py 2026-12-01 2027-01-01`; lift a suspension after reading the persona: `... share_report.py --restore <persona-id>`
- California SB 243 annual crisis report (first due 1 Jul 2027): `PYTHONPATH=. python ../scripts/crisis_report.py 2026-07-01 2027-07-01`

## Backups and restore

Back up the database nightly (`pg_dump`) **and** the encryption key. Test a restore. Deleted accounts are removed from the
live database immediately; they remain in backups until those expire, so state a backup retention period in the Privacy Policy.

## Watch

- Log lines containing `NOT recorded` or `NOT sent` (crisis events, usage events, receipts) mean a compliance or billing record is missing.
- `a CANCELLED subscription was charged again` means a refund is owed.
- Chargeback rate (keep under ~1%): `invoices` rows with `status = 'disputed'`.

## Web app routing

The web app has real URLs (`/meet/mara`, `/chat/<id>`). Build it in two steps, every deploy, in this order:

```bash
cd frontend && npm run build
cd ../backend && PYTHONPATH=. python ../scripts/build_site.py   # reads the starters from DATABASE_URL, uses FRONTEND_BASE_URL
```

The second step prerenders the public pages (S5.1) so search engines and link previews get real content: home, every
`/meet/<slug>`, `/safety` (the published crisis protocol), `/legal`, plus `sitemap.xml` and `robots.txt`. Run it again
after a starter or a published text changes; it refuses a `dist` it already filled in, so rebuild the frontend first.

Serve `frontend/dist` with this rule: **the file, else `<path>/index.html`, else `app.html`** (never `index.html`, which is
now the home page; `app.html` is the app marked `noindex`). `/api/` goes to the backend.

- nginx: `location / { try_files $uri $uri/index.html /app.html; }`
- Caddy: `try_files {path} {path}/index.html /app.html` then `file_server`

**Shared-link previews (S5.6):** set `SITE_DIST_DIR` to the built `frontend/dist` and send `/shared/` to the backend as
well as `/api/` (nginx: `location /shared/ { proxy_pass http://backend; }`). Without it, shared links still work but
unfurl without the character's name and face.

## Free use

`FREE_MODEL_ID` and `FREE_DAILY_BUDGET_USD` are required in production. When the budget is spent, guests and free users get a
"come back later" message; paying users do not notice. Watch `scripts/usage_report.py` and raise it deliberately.
