# WhatsApp Medical Information Chatbot

A student portfolio project. A user sends a health question on WhatsApp in **English, Hindi or Marathi**
(including Roman script like `mujhe bukhar hai`) and gets a **short, sourced answer in the same language**.
It answers only from free, trusted sources (MedlinePlus and openFDA drug labels) using RAG.

> **General information only. Not medical advice.** The bot never diagnoses and never gives doses.

## How it works

```
WhatsApp -> Meta Cloud API -> POST /webhook (Flask)
   1. Emergency keywords?  -> reply 112 / 108, AI is skipped
   2. LLM: detect language + translate question to English
   3. Retriever: top 4 matching chunks from ./kb (ChromaDB locally, BM25 keyword mode on Render)
   4. LLM: answer ONLY from those chunks, in the user's language
   5. Code adds source line + fixed disclaimer
   6. Graph API /messages -> user
```

| File | Job |
|---|---|
| `fetch_data.py` | Downloads MedlinePlus topics and openFDA labels, cleans them, writes `./kb/*.txt` |
| `app.py` | Webhook, emergency/greeting checks, rate limit, RAG, safety guards, `/health`, `/privacy` |
| `Procfile` / `render.yaml` | Production server command (`gunicorn`, 1 worker / 4 threads) and Render config |
| `docs/privacy.html` | Static mobile-friendly privacy policy (hosted on GitHub Pages and served at `/privacy`) |
| `tests/test_basic.py` | Offline `pytest` suite covering safety guards, webhook, greetings, and rate limiting |
| `requirements-dev.txt` | Dev/test dependencies (`pytest`) |
| `MANUAL_STEPS.md` | Personal checklist of secrets, Meta/Render/GitHub Pages steps, and live WhatsApp tests |
| `.env` | Your secrets (not in git) |

## 1. Setup

```bash
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env              # then edit .env
python fetch_data.py              # fills ./kb (takes a few minutes because of rate limiting)
python app.py ingest              # builds the ChromaDB index (first run downloads a small embedding model)
```

Test the brain **without WhatsApp** first:

```bash
python app.py ask "mujhe bukhar hai, kya karun?"
python app.py ask "What are the side effects of ibuprofen?"
python app.py ask "mala chhatit dukhtay"        # emergency: instant 112/108 reply
```

Then start the server:

```bash
python app.py                      # runs on http://localhost:5000
```

## 2. Environment variables

| Name | Meaning |
|---|---|
| `WA_VERIFY_TOKEN` | Any string you invent. Must be identical in `.env` and the Meta dashboard |
| `WA_ACCESS_TOKEN` | Temporary (24 h) or permanent System User token |
| `WA_PHONE_NUMBER_ID` | Meta dashboard > WhatsApp > API Setup |
| `WA_APP_SECRET` | Optional. App settings > Basic > App secret. Enables signature checking |
| `LLM_PROVIDER` / `LLM_API_KEY` / `LLM_MODEL` | `gemini` (recommended free tier), `claude` (code default), `openai`, `ollama`. Set `LLM_MODEL` explicitly to a current model name |
| `RETRIEVER` | `chroma` (default locally) or `keyword` (pure-Python BM25, default when `RENDER` is set). Explicit `RETRIEVER` always wins |
| `MIN_KEYWORD_SCORE` | Optional. Minimum BM25 score in `keyword` mode (default `2.0`). Chunks below it are ignored |
| `RATE_LIMIT_PER_HOUR` | Optional. Max non-emergency messages per sender per hour in memory (default `15`) |
| `OPENFDA_API_KEY` | Optional. Free key from `open.fda.gov` for higher `fetch_data.py` rate limits |
| `TWILIO_ACCOUNT_SID` | Optional (Twilio mode). Twilio Console > Account Info > Account SID |
| `TWILIO_AUTH_TOKEN` | Optional (Twilio mode). Twilio Console > Account Info > Auth Token (used for REST auth and signature check) |
| `TWILIO_WHATSAPP_FROM` | Optional (Twilio mode). Twilio sandbox sender number, e.g. `whatsapp:+14155238886` |
| `PUBLIC_BASE_URL` | Optional (Twilio mode). Your Render URL with **no trailing slash** (used to verify `X-Twilio-Signature`) |

## 3. Expose your laptop with ngrok

Meta needs a public HTTPS URL.

```bash
ngrok http 5000
```

Copy the `https://xxxx.ngrok-free.app` address. The free URL changes every time you restart ngrok,
so you must update the callback URL in Meta again after a restart.

## 4. Create the Meta app and register the webhook

(Menu names change from time to time; the idea stays the same.)

1. Go to <https://developers.facebook.com> > **My Apps** > **Create App** > type **Business**.
2. On the app dashboard add the **WhatsApp** product.
3. Open **WhatsApp > API Setup**. You get a free **test number**, a **Phone number ID** and a
   temporary access token. Put them into `.env`.
4. In "To", add your own phone number as a recipient and confirm the code WhatsApp sends you.
5. Open **WhatsApp > Configuration > Webhook > Edit**:
   - **Callback URL:** `https://xxxx.ngrok-free.app/webhook`
   - **Verify token:** same value as `WA_VERIFY_TOKEN`
   - Click **Verify and save** (Meta sends the `GET /webhook` check; the server must be running).
6. Under **Webhook fields**, click **Subscribe** next to **messages**.

## 5. Permanent token via a System User

The temporary token dies after about 24 hours (symptom: Graph API error **401**).

1. Go to <https://business.facebook.com> > **Business Settings**.
2. **Users > System Users > Add**. Name it, role **Admin**.
3. **Add Assets**: choose your **App** (full control) and your **WhatsApp account** (full control).
4. Click **Generate New Token**, pick your app, set expiry to **Never**, tick
   `whatsapp_business_messaging` and `whatsapp_business_management`.
5. Copy the token into `WA_ACCESS_TOKEN` in `.env`. It is shown only once.

## 6. Test with the Meta test number

1. Server and ngrok running, webhook verified and subscribed to `messages`.
2. From your phone (the one you added as recipient) send a message **to the test number**.
   Examples:
   - `What is dengue?`
   - `mujhe bukhar hai`
   - `मधुमेह म्हणजे काय?`
   - `chest pain ho raha hai` (should give the 112 / 108 emergency reply)
3. You should get an answer, a source line and the disclaimer in your language.

Notes: the user must message first. The bot can only reply freely within 24 hours of the user's last message.
If nothing arrives, check the terminal for `[error] send failed ...`.

## 7. Deploy for real users (free tier)

For the full tick-box checklist with exact placeholders, open **[MANUAL_STEPS.md](MANUAL_STEPS.md)**.

1. **Commit `kb/`, never `.env`:** run `python fetch_data.py` locally and commit `./kb/*.txt` so the free host can build its index automatically on startup (free hosts wipe local files on restart). Confirm `.env` is ignored by `.gitignore`.
2. **Host the privacy policy on GitHub Pages:** in your GitHub repo go to **Settings > Pages**, pick branch `main` and folder `/docs`, and save. Replace `[YOUR EMAIL HERE]` in `docs/privacy.html` and below. Flask also serves the same page at `/privacy`.
3. **Deploy on Render (free web service):** create a Web Service from your GitHub repo (or use `render.yaml`). Render runs `pip install -r requirements.txt` and starts `gunicorn app:app --workers 1 --threads 4 --timeout 120` (from `Procfile`).
   - **Memory note (512 MB limit):** Render's free tier has 512 MB RAM, which ChromaDB + its ONNX embedding model exceeds. When `RENDER` is set (and in `render.yaml`), `RETRIEVER` defaults to `keyword` (pure-Python BM25 in memory, never imports `chromadb`). Local development still defaults to **ChromaDB**.
4. **Set environment variables in Render:** add `WA_VERIFY_TOKEN`, `WA_ACCESS_TOKEN`, `WA_PHONE_NUMBER_ID`, `WA_APP_SECRET`, `LLM_PROVIDER`, `LLM_API_KEY`, and `LLM_MODEL` (plus optional `RATE_LIMIT_PER_HOUR`, `MIN_KEYWORD_SCORE`). `RETRIEVER=keyword` is set in `render.yaml`. No secret values belong in git.
5. **Add a real WhatsApp number in Meta:** go to **WhatsApp > API Setup > Add phone number**. Use a spare SIM that is **not** already on WhatsApp or WhatsApp Business, verify by SMS/call, and wait for the display name review. Update `WA_PHONE_NUMBER_ID` to the real number's ID.
6. **Point the webhook to Render:** set Callback URL to `https://<your-render-app>.onrender.com/webhook` with your `WA_VERIFY_TOKEN`, verify and save, and subscribe to `messages`.
7. **Switch the Meta app to Live mode:** in **App settings > Basic**, paste your GitHub Pages privacy policy URL, add an app icon and category, then switch the app to **Live**.
8. **Share the bot:** create a `https://wa.me/<countrycode+number>` link and generate a free QR code pointing to it.
9. **Optional uptime ping:** set up a free **UptimeRobot** monitor pinging `https://<your-render-app>.onrender.com/health` (returns `ok`) every 5 minutes to reduce cold starts.

## 7b. Twilio sandbox mode (alternative to Meta for demos)

You can run this bot through **Twilio's WhatsApp Sandbox** without removing Meta Cloud API mode (`/webhook`):

- **Why:** Meta requires business verification before a live app can message arbitrary real users. Twilio's sandbox lets you demo the bot immediately on real phones while testing or waiting for Meta verification.
- **How users join:** every sandbox user must first send `join <code>` (shown in your Twilio Console) to the Twilio sandbox number before the bot can reply.
- **Webhook URL:** set Twilio's **When a message comes in** webhook to **`<PUBLIC_BASE_URL>/twilio`** with method **`POST`**.
- **Limits change:** Twilio trial credits, sandbox expiration, and 24-hour WhatsApp session rules can change over time, so check the Twilio Console before demos.
- **Same safety pipeline:** `/twilio` checks `X-Twilio-Signature` (HMAC-SHA1), deduplicates on `MessageSid`, sends `NON_TEXT_MSG` if `NumMedia > 0`, hashes `From` for the hourly rate limit, runs the emergency check first (no AI), and replies through Twilio's REST API with a 1500-character cap.

## 8. Compliance and privacy

- **Narrow health-information scope:** this bot only answers general health questions from MedlinePlus and openFDA (with a fixed greeting/help reply and no general-purpose assistant features). Meta's WhatsApp Business policy restricts general-purpose AI chatbots, so review the latest WhatsApp Business Solution Terms before launching.
- **Third-party AI processing:** free LLM tiers (such as Gemini free tier) may use prompts to improve their products. Users should **not** share personal details or medical records.
- **Minimal data:** no database stores chats, phone numbers, or health data. Logs record only message IDs and message type. Rate limiting keeps a SHA-256 hash of the sender number in memory only for 1 hour (cleared on restart).
- **Contact:** `manali23.patil.00@gmail.com`

## Safety rules built into the code

- **Emergency check first**, keyword based, English / Hindi / Marathi / Roman script, no AI involved.
- **Answers only from retrieved chunks.** If the chunks are not close enough (`MAX_DISTANCE`),
  the bot says it does not know and suggests a doctor or pharmacist.
- **No diagnosis, no doses:** dosage sections are never downloaded, dose-like sentences are removed
  from the data, the prompt forbids doses, and a regex blocks any answer containing one.
- **Fixed disclaimer and emergency texts** written by us, not generated by the AI.
- **Privacy (DPDP Act mindset):** no database of chats, no storing phone numbers or message text.
  Logs contain only message id and type. The question text does go to the LLM provider for processing;
  say so in your project report. Only the last 1000 message ids are kept in memory to ignore duplicate deliveries.

## Swap the LLM

Set `LLM_PROVIDER` in `.env` to `claude`, `openai`, `gemini` or `ollama` (free, local, no key). Change the model
with `LLM_MODEL`. All provider code lives in one function, `ask_llm()` in `app.py`.

## Viva / interview cheat sheet

- **What is RAG?** Search your own documents first, then give only the found text to the LLM, so answers
  are grounded and sourced instead of invented.
- **Why translate to English before search?** The knowledge base is English; one embedding space is simpler and more accurate.
- **Why is the emergency check not AI?** Speed, predictability, and no chance of the model "talking" in a crisis.
- **Why return 200 immediately and use a thread?** Meta retries if the webhook is slow, causing duplicate replies.
- **How do you stop hallucination and doses?** Retrieval only, strict prompt, no dosage data stored, regex guard, fixed disclaimer.
- **Why run Gunicorn with `--workers 1 --threads 4`?** Multiple workers each have separate memory, which would break the shared in-memory message deduplication and rate limiter. Threads handle concurrent requests while sharing one copy of state (and keeping RAM lower on a 512 MB host).
- **How does the bot survive restarts on a free host?** Free hosts wipe local disk on restart, so `./kb/*.txt` is committed to git and `ensure_index_ready()` automatically rebuilds the ChromaDB index at startup behind a thread lock if it is empty.
- **How does rate limiting protect privacy and API quota?** Counters are kept only in memory for 1 hour and keyed by a one-way SHA-256 hash of the sender number, so raw phone numbers are never stored or logged. Emergency messages always bypass the rate limit.
- **Why handle greetings and retries in code?** Fixed greeting/help replies answer common words (`hi`, `namaste`, `madad`) instantly without spending free LLM quota, and a single retry on HTTP 429/5xx absorbs brief rate-limit spikes before falling back to `ERROR_MSG`.
- **Why use keyword search (BM25) on the server instead of ChromaDB?** Render's free tier only provides 512 MB of RAM, and ChromaDB plus its local ONNX embedding model (`all-MiniLM-L6-v2`) exceeds that limit and gets killed with Out of Memory. Pure-Python BM25 uses only the standard library, builds in memory from `./kb`, never imports `chromadb`, and fits comfortably in a tiny fraction of 512 MB.
- **What is the trade-off between BM25 keyword search and embedding (ChromaDB) search?** BM25 is fast, tiny in RAM, and strong on exact medical terms (like `dengue` or `ibuprofen`), but it misses synonyms or paraphrasing (e.g., matching words that don't share exact spelling). Embeddings capture semantic meaning across differently worded questions, at the cost of much higher memory and startup time—which is why local development uses ChromaDB and the 512 MB server uses BM25.
- **Why does `/twilio` return an empty `<Response></Response>` and reply via REST?** Twilio only waits about 15 seconds for a webhook response. Running the LLM and retrieval in a background thread, returning empty TwiML immediately (`200 OK`, `text/xml`), and sending the final answer via Twilio's REST API avoids timeouts and duplicate retries.
- **Why validate `X-Twilio-Signature` with HMAC-SHA1?** Anyone who discovers the `/twilio` URL could send fake POST requests and burn free LLM quota or spam replies. Verifying `X-Twilio-Signature` against `TWILIO_AUTH_TOKEN`, the exact `PUBLIC_BASE_URL/twilio` URL, and sorted form parameters confirms the request really came from Twilio.
- **Why share one `handle_message()` function between Meta and Twilio?** Both channels go through the exact same safety rules—emergency check first, hashed rate limit, greeting check, dose blocking, and fixed disclaimer—so neither channel can accidentally drift out of sync.
- **Limitations:** keyword emergency check can miss unusual wording or trigger false alarms; sources are US-based
  (drug brand names in India differ); small knowledge base; translation errors are possible; threads and in-memory
  state suit a demo, not heavy production traffic.

## Ideas to extend

India-specific sources, a proper task queue, a "not helpful" feedback button,
evaluation set of 50 questions with expected sources.

Data credits: MedlinePlus (National Library of Medicine) and openFDA (U.S. FDA).
