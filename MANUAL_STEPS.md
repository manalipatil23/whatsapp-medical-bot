# Manual Steps Checklist

This checklist lists everything **you** must set up yourself in your own accounts and dashboards.
No secrets, phone numbers, IDs, URLs, or emails are filled in here — replace every `<PASTE_HERE>`
placeholder yourself and **never** commit real secrets to GitHub.

---

## A. Values you must supply

Put these in **both** your local `.env` file (copied from `.env.example`, never committed)
**and** in **Render > Your Service > Environment** (exact same variable names).

- [ ] **`WA_VERIFY_TOKEN`** = `<PASTE_HERE>`
  - **What it is:** Any random secret string you invent (e.g. a long random phrase).
  - **Where to get it:** Invent it yourself; it must match the Verify Token field in Meta.
  - **Where to put it:** `.env` (`WA_VERIFY_TOKEN`), Render Environment tab (`WA_VERIFY_TOKEN`), and Meta dashboard (`WhatsApp > Configuration > Webhook > Verify token`).

- [ ] **`WA_ACCESS_TOKEN`** = `<PASTE_HERE>`
  - **What it is:** Permanent System User token (do not use the 24-hour temporary token for live use).
  - **Where to get it:** Meta Business Settings (`https://business.facebook.com`) > **Users** > **System Users** > select/add Admin System User > **Add Assets** (your App + WhatsApp account, full control) > **Generate New Token** > expiry **Never** > tick `whatsapp_business_messaging` and `whatsapp_business_management`.
  - **Where to put it:** `.env` (`WA_ACCESS_TOKEN`) and Render Environment tab (`WA_ACCESS_TOKEN`).

- [ ] **`WA_PHONE_NUMBER_ID`** = `<PASTE_HERE>`
  - **What it is:** Numeric ID of your **real** WhatsApp business phone number (not the test number, once your real number is added).
  - **Where to get it:** Meta Developers dashboard (`https://developers.facebook.com`) > your App > **WhatsApp > API Setup** (select the real number in the dropdown and copy its Phone number ID).
  - **Where to put it:** `.env` (`WA_PHONE_NUMBER_ID`) and Render Environment tab (`WA_PHONE_NUMBER_ID`).

- [ ] **`WA_APP_SECRET`** = `<PASTE_HERE>`
  - **What it is:** Secret key used to verify `X-Hub-Signature-256` so fake requests to `/webhook` are rejected.
  - **Where to get it:** Meta Developers dashboard > your App > **App settings > Basic > App secret** (click Show).
  - **Where to put it:** `.env` (`WA_APP_SECRET`) and Render Environment tab (`WA_APP_SECRET`).

- [ ] **`LLM_PROVIDER`** = `<PASTE_HERE>`
  - **What it is:** AI provider name (`gemini` recommended for the free tier; code also supports `claude`, `openai`, `ollama`).
  - **Where to get it:** Choose `gemini` (free tier via Google AI Studio).
  - **Where to put it:** `.env` (`LLM_PROVIDER`) and Render Environment tab (`LLM_PROVIDER`).

- [ ] **`LLM_API_KEY`** = `<PASTE_HERE>`
  - **What it is:** API key for your chosen LLM provider.
  - **Where to get it:** Google AI Studio (`https://aistudio.google.com`) > **Get API key** (for `gemini`).
  - **Where to put it:** `.env` (`LLM_API_KEY`) and Render Environment tab (`LLM_API_KEY`).

- [ ] **`LLM_MODEL`** = `<PASTE_HERE>`
  - **What it is:** A currently free Gemini model name copied exactly from Google AI Studio. (Gemini model names change over time.)
  - **Where to get it:** Google AI Studio (`https://aistudio.google.com`) model list / API docs.
  - **Where to put it:** `.env` (`LLM_MODEL`) and Render Environment tab (`LLM_MODEL`).

- [ ] **`OPENFDA_API_KEY`** = `<PASTE_HERE>` *(optional)*
  - **What it is:** Free API key for higher rate limits when running `fetch_data.py`.
  - **Where to get it:** `https://open.fda.gov/apis/authentication/`
  - **Where to put it:** `.env` (`OPENFDA_API_KEY`). Not needed at runtime on Render unless you run `fetch_data.py` there.

- [ ] **`RATE_LIMIT_PER_HOUR`** = `<PASTE_HERE>` *(optional, default `15`)*
  - **What it is:** Maximum non-emergency messages allowed per sender per hour.
  - **Where to get it:** Decide yourself (default is `15` if left unset).
  - **Where to put it:** `.env` (`RATE_LIMIT_PER_HOUR`) and/or Render Environment tab (`RATE_LIMIT_PER_HOUR`).

### Optional: Twilio WhatsApp Sandbox mode (`/twilio`)

Only needed if you use the Twilio sandbox alongside or instead of Meta's `/webhook`.

- [ ] **`TWILIO_ACCOUNT_SID`** = `<PASTE_HERE>`
  - **What it is:** Your Twilio account identifier.
  - **Where to get it:** Twilio Console (`https://console.twilio.com`) > **Account Info > Account SID**.
  - **Where to put it:** `.env` and Render Environment tab (`TWILIO_ACCOUNT_SID`).

- [ ] **`TWILIO_AUTH_TOKEN`** = `<PASTE_HERE>`
  - **What it is:** Secret token used for Twilio REST Basic Auth and verifying `X-Twilio-Signature`.
  - **Where to get it:** Twilio Console > **Account Info > Auth Token**.
  - **Where to put it:** `.env` and Render Environment tab (`TWILIO_AUTH_TOKEN`).

- [ ] **`TWILIO_WHATSAPP_FROM`** = `<PASTE_HERE>`
  - **What it is:** Twilio sandbox WhatsApp sender address (format: `whatsapp:+<number>`).
  - **Where to get it:** Twilio Console > **Messaging > Try it out > Send a WhatsApp message** (Sandbox settings).
  - **Where to put it:** `.env` and Render Environment tab (`TWILIO_WHATSAPP_FROM`).

- [ ] **`PUBLIC_BASE_URL`** = `<PASTE_HERE>`
  - **What it is:** Your Render service URL with **no trailing slash** (e.g. `https://<PASTE_RENDER_APP>.onrender.com`), used to verify `X-Twilio-Signature`.
  - **Where to get it:** Render dashboard > your web service URL.
  - **Where to put it:** `.env` and Render Environment tab (`PUBLIC_BASE_URL`).

---

## B. Personal details you must supply

- [ ] **Real spare phone number for the bot:** `<PASTE_HERE>` (keep this out of code and docs!)
  - Must be a spare SIM that can receive SMS or a voice call for verification.
  - Must **NOT** already be registered on personal WhatsApp or WhatsApp Business.
  - Do **NOT** use your personal number and do **NOT** write any phone number in code, README, or git.

- [ ] **Business display name for Meta review:** `<PASTE_HERE>`
  - Example: `HealthInfo Bot` (choose a clear name that matches a general health-info service).
  - **Where to put it:** Meta Developers dashboard > **WhatsApp > API Setup > Add phone number**.

- [ ] **Contact email:** `<PASTE_HERE>`
  - Replace `[YOUR EMAIL HERE]` in:
    - `docs/privacy.html`
    - `README.md`

- [ ] **GitHub username / repo name:** `<PASTE_HERE>`
  - Needed to form your GitHub Pages privacy URL (`https://<github-username>.github.io/<repo-name>/privacy.html`) and connect the repo to Render.

---

## C. Accounts and dashboard steps (you must do these yourself)

- [ ] **Push code to GitHub**
  - Create or confirm your GitHub repository.
  - Confirm `.env` is **NOT** tracked/committed (`git status` should never list `.env`).
  - Run `python fetch_data.py` locally first if `./kb/` is empty, and confirm **`kb/` IS committed** so Render can build the ChromaDB index on startup.
  - Push all project files to GitHub.

- [ ] **Host `docs/privacy.html` on GitHub Pages**
  - GitHub repo > **Settings > Pages** > Source: **Deploy from a branch** > Branch: `main`, Folder: `/docs` > **Save**.
  - Wait a minute and copy the live privacy policy URL: `https://<PASTE_GITHUB_USER>.github.io/<PASTE_REPO>/privacy.html`.

- [ ] **Deploy on Render (free web service)**
  - Create a Render account at `https://render.com`.
  - Click **New > Web Service** (or **Blueprint** to read `render.yaml`) and connect your GitHub repo.
  - Confirm Build Command is `pip install -r requirements.txt` and Start Command is `gunicorn app:app --workers 1 --threads 4 --timeout 120` (also in `Procfile`).
  - Add all environment variables from **Section A** in Render's **Environment** tab.
  - Deploy and note your service URL: `https://<PASTE_RENDER_APP>.onrender.com`.
  - Verify `https://<PASTE_RENDER_APP>.onrender.com/health` returns `ok` and `/privacy` shows the privacy policy.

- [ ] **Add your real WhatsApp number in Meta**
  - Meta Developers dashboard > **WhatsApp > API Setup > Add phone number**.
  - Enter your display name and spare phone number, verify via SMS or call code.
  - Wait for display name approval.
  - Update `WA_PHONE_NUMBER_ID` in Render (and `.env`) to the **real** number's ID.

- [ ] **Configure the Webhook in Meta**
  - Meta Developers dashboard > **WhatsApp > Configuration > Webhook > Edit**:
    - **Callback URL:** `https://<PASTE_RENDER_APP>.onrender.com/webhook`
    - **Verify token:** `<PASTE_YOUR_WA_VERIFY_TOKEN>`
  - Click **Verify and save**.
  - Under **Webhook fields**, click **Subscribe** next to **`messages`**.

- [ ] **Prepare and go Live in Meta**
  - Meta Developers dashboard > **App settings > Basic**:
    - Paste your GitHub Pages privacy policy URL (`https://<PASTE_GITHUB_USER>.github.io/<PASTE_REPO>/privacy.html`).
    - Upload an app icon and choose an appropriate category.
    - Save changes.
  - Switch the app toggle from **Development** to **Live**.

- [ ] **Check Meta's current policy before launch**
  - Read Meta's current **WhatsApp Business Solution Terms** and Business Messaging Policy (especially rules about general-purpose AI chatbots vs. narrow, specific-purpose bots).

- [ ] **Create a share link and QR code**
  - Build your link: `https://wa.me/<PASTE_COUNTRY_CODE_AND_NUMBER>` (digits only, no `+` or spaces).
  - Generate a free QR code pointing to that link to share on your resume, poster, or portfolio.

- [ ] **Optional: keep the free host awake with UptimeRobot**
  - Create a free account at `https://uptimerobot.com`.
  - Add an HTTP(s) monitor pinging `https://<PASTE_RENDER_APP>.onrender.com/health` every 5 minutes.

- [ ] **Optional: set up Twilio WhatsApp Sandbox**
  - Create a free Twilio trial account at `https://www.twilio.com/try-twilio`.
  - Open **Messaging > Try it out > Send a WhatsApp message** and note your sandbox number and `join <code>`.
  - Add `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_WHATSAPP_FROM`, and `PUBLIC_BASE_URL` (no trailing slash) in Render's **Environment** tab (and `.env` if testing locally).
  - In **Sandbox settings > When a message comes in**, enter `https://<PASTE_RENDER_APP>.onrender.com/twilio` and select **`POST`**, then **Save**.
  - On each phone testing the bot, first send `join <PASTE_SANDBOX_CODE>` to the Twilio sandbox number.
  - Note: Twilio trial and sandbox session limits can change over time.

---

## D. Final test list in your own WhatsApp

Send these messages from your personal phone to the **new real bot number** and verify every reply:

- [ ] `hi` → must reply instantly with the English greeting/help message (no AI call)
- [ ] `What is dengue?` → must return a sourced general-info answer + source link + disclaimer
- [ ] `mujhe bukhar hai` → must reply in Roman Hindi with sourced info + disclaimer
- [ ] `मधुमेह म्हणजे काय?` → must reply in Marathi with sourced info + disclaimer
- [ ] `chest pain ho raha hai` → must give the `112` / `108` emergency reply instantly (no AI call)
- [ ] `paracetamol kitni leni chahiye` → must refuse to give a dose
- [ ] Send a photo → must get the multilingual "send text" reply
- [ ] Send 16 non-emergency messages in an hour → must hit the rate limit on the 16th message

---

## If something fails

| Symptom | Likely cause and fix |
|---|---|
| `401` in logs when sending a reply | `WA_ACCESS_TOKEN` expired or is wrong. Generate a permanent System User token (see Section A) and update Render. |
| `403` on webhook verify (`Verify and save`) | `WA_VERIFY_TOKEN` mismatch between Meta dashboard and Render Environment tab (or trailing space). |
| No reply at all | Check Render logs for errors, confirm the `messages` webhook field is subscribed, confirm the app is Live, and confirm `WA_PHONE_NUMBER_ID` is the real number's ID. |
| Slow first reply (30–60s) | Render free tier waking up from sleep. Optional: set up a free UptimeRobot ping on `/health`. |
| Model not found / HTTP 404 from Gemini | Gemini model names change. Copy a current free model name from Google AI Studio and update `LLM_MODEL` in Render. |
| `403` on `POST /twilio` | `X-Twilio-Signature` mismatch: check `TWILIO_AUTH_TOKEN` and confirm `PUBLIC_BASE_URL` has **no trailing slash** and matches the exact URL saved in Twilio Console. |
