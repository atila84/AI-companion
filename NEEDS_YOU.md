# What I need from you

Everything below is outside what code alone can fix. Until it is done, the app is **not ready for real users**.
Production (`APP_ENV=production`) refuses to start while any development stub is still on, so nothing here can be skipped by accident.

## 1. Accounts and vendors (blocking launch)

| # | What | Why it is needed | What you do | What I do after |
|---|------|------------------|-------------|-----------------|
| 1 | **High-risk merchant account + payment processor** (backlog S4.1.1) | Billing runs on a fake `dev_stub` that takes no money. Mainstream processors may refuse an intimate/companion product. | Apply to a processor that accepts the category; send me the API docs, keys (in `.env`, not chat) and the webhook signing secret. | Add one provider class + registry entry; set `BILLING_PROVIDER`, `BILLING_WEBHOOK_SECRET`, `BILLING_DESCRIPTOR`. |
| 2 | **Age-verification vendor** | Without one the 18+ tier stays closed for everyone. `dev_stub` approves everybody and is refused in production. | Choose and sign up with a vendor (open decision #2); give me the API docs and keys. | Add the provider class; set `AGE_VERIFICATION_PROVIDER`. |
| 3 | **Email sending (SMTP)** | Confirmation links, password resets and receipts are only printed to the server log unless set up. | For local testing your Gmail works (see `USAGE.md`). For real users get a sending service (Postmark, Mailgun, Amazon SES) and a domain. | Nothing in code; you set `EMAIL_BACKEND=smtp`, `SMTP_*`, `EMAIL_FROM` (see `OPERATIONS.md`). |
| 4 | **Hosting, domain, HTTPS** | Production needs HTTPS origins and secure cookies. | Pick a server, a domain and a reverse proxy (Caddy or nginx). | Help with the Docker setup in `OPERATIONS.md`. |

## 2. Legal review (blocking launch)

All of this text is a **draft written by me, not legal advice**. Have a lawyer review and correct it:

- `backend/src/legal/TERMS.md` and `PRIVACY.md` (liability, governing law, backup retention period and contact are blank)
- `backend/src/services/safety/DISCLOSURES.md` (AI and suitability notices, California SB 243 wording)
- `backend/src/services/safety/CRISIS_PROTOCOL.md`
- Anything required for your market (age-gating law, adult-content rules, GDPR/CCPA).

After edits, bump `LEGAL_VERSION` in `backend/src/api/routes/legal.py`. Every user is then asked to accept again.

## 3. Business decisions (I used placeholders)

All marked `[VALIDATE]` in the code and docs.

- **Prices and plans** (`config.py`): companion and intimate tier prices.
- **Fair-use limits** per tier (messages, images and videos per day, daily cost budget). Check them against real unit economics (`VISION.md` §5). Run `scripts/usage_report.py` on real usage.
- **Vendor price table** (`services/usage/pricing.py`; token counts are now the vendors' real ones, the prices are not): check against the vendors' current price lists.
- **Which models** you will actually offer, especially the uncensored/intimate one, and who hosts it.
- **Free-tier memory window**: built with a placeholder of 14 days (`memory_window_days` in `config.py`); tell me the number you want.

## 4. Things to do yourself

- **Back up `MESSAGE_ENCRYPTION_KEYS`** somewhere separate from the database. Losing it makes every stored chat unreadable.
- **Schedule the billing sweep** with cron every few minutes (command in `OPERATIONS.md`).
- **Crisis report**: California requires the first annual report by **1 Jul 2027** (`scripts/crisis_report.py`).
- **Local `.env`**: I added `AGE_VERIFICATION_PROVIDER=dev_stub` to your gitignored `backend/.env` so your local 18+ testing works. Remove it if you do not want that.

## 5. Status of what I could build myself

Everything buildable without a decision from you is done. Left: your decisions and vendors (sections 1 to 3). (Email verification at sign-up is done; it needs section 1 item 3, real email sending, to work for real users.)
