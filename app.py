"""
app.py - WhatsApp medical-information chatbot (student portfolio project)

What happens to ONE incoming message:

  WhatsApp user -> Meta -> POST /webhook
     1. Emergency keyword check  (plain Python, NO AI)  -> 112 / 108 reply
     2. Per-user rate limit      (SHA-256 hash, memory) -> polite wait message
     3. Greeting / help check    (plain Python, NO AI)  -> fixed welcome/help reply
     4. LLM call #1: detect language (en/hi/mr, native or Roman script)
                     + translate the question to English
     5. Retriever: fetch up to 4 matching chunks from ./kb
                   (ChromaDB locally, or lightweight BM25 keyword mode on Render)
     6. LLM call #2: answer ONLY from those chunks, in the user's language
     7. Safety guards in code (no doses) + fixed disclaimer + source line
     8. Send through Graph API  /{PHONE_NUMBER_ID}/messages

Commands:
    python app.py ingest                    build the vector index from ./kb (run once after fetch_data.py)
    python app.py ask "mujhe bukhar hai"    test the whole pipeline WITHOUT WhatsApp
    python app.py                           start the Flask server on port 5000
"""

import base64
import hashlib
import hmac
import json
import math
import os
import re
import sys
import threading
import time
from collections import Counter, OrderedDict, deque
from pathlib import Path

import requests
from dotenv import load_dotenv
from flask import Flask, Response, request

load_dotenv()  # reads the .env file (never committed to git)

# --------------------------------------------------------------------------
# 1. CONFIG  (all secrets come from environment variables)
# --------------------------------------------------------------------------
WA_VERIFY_TOKEN = os.getenv("WA_VERIFY_TOKEN", "")        # any string you invent; must match Meta dashboard
WA_ACCESS_TOKEN = os.getenv("WA_ACCESS_TOKEN", "")        # temporary or System User token
WA_PHONE_NUMBER_ID = os.getenv("WA_PHONE_NUMBER_ID", "")  # from Meta dashboard > API Setup
WA_APP_SECRET = os.getenv("WA_APP_SECRET", "")            # optional: verifies requests really come from Meta
GRAPH_VERSION = os.getenv("GRAPH_VERSION", "v21.0")

# Optional Twilio WhatsApp Sandbox mode (keeps Meta /webhook untouched)
TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")
TWILIO_WHATSAPP_FROM = os.getenv("TWILIO_WHATSAPP_FROM", "")  # e.g. whatsapp:+14155238886
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")  # Render URL, no trailing slash

RAW_LLM_PROVIDER = os.getenv("LLM_PROVIDER", "").strip()
LLM_PROVIDER = (RAW_LLM_PROVIDER or "claude").lower()  # claude | openai | gemini | ollama
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
DEFAULT_MODELS = {                                           # change with LLM_MODEL if a name is outdated
    "claude": "claude-haiku-5-5",
    "openai": "gpt-4o-mini",
    "gemini": "gemini-2.0-flash",                            # Gemini names change; set LLM_MODEL explicitly
    "ollama": "llama3.1",
}
RAW_LLM_MODEL = os.getenv("LLM_MODEL", "").strip()
LLM_MODEL = RAW_LLM_MODEL or DEFAULT_MODELS.get(LLM_PROVIDER, "")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")


def _get_int_env(name, default):
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        print(f"[warning] invalid integer for {name}; using default {default}")
        return default


def _get_float_env(name, default):
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        print(f"[warning] invalid number for {name}; using default {default}")
        return default


def resolve_retriever(env=None):
    """Return 'keyword' on Render (RENDER env var set), else 'chroma'. Explicit RETRIEVER wins."""
    src = os.environ if env is None else env
    explicit = src.get("RETRIEVER", "").strip().lower()
    if explicit:
        return explicit
    return "keyword" if src.get("RENDER", "").strip() else "chroma"


BASE_DIR = Path(__file__).resolve().parent
KB_DIR = BASE_DIR / "kb"
PRIVACY_HTML = BASE_DIR / "docs" / "privacy.html"
CHROMA_DIR = str(BASE_DIR / "chroma_store")
COLLECTION_NAME = "medical_kb"
RETRIEVER = resolve_retriever()                        # "chroma" (local) | "keyword" (BM25, low RAM)
TOP_K = 4                                              # number of chunks given to the LLM
MAX_DISTANCE = _get_float_env("MAX_DISTANCE", 0.75)    # Chroma cosine distance; bigger = less similar
MIN_KEYWORD_SCORE = _get_float_env("MIN_KEYWORD_SCORE", 2.0)  # minimum BM25 score in keyword mode
BM25_K1 = 1.5
BM25_B = 0.75
MAX_INPUT_CHARS = 500                                  # cut very long messages (cost + abuse control)
RATE_LIMIT_PER_HOUR = _get_int_env("RATE_LIMIT_PER_HOUR", 15)
RATE_LIMIT_WINDOW_SECONDS = 3600
LLM_RETRY_DELAY_SECONDS = 2

app = Flask(__name__)


# --------------------------------------------------------------------------
# 2. FIXED TEXTS  (safety-critical text is written by us, NOT generated by AI)
#    Keys: en, hi (Devanagari), mr (Devanagari), hi_rom (Hindi in English
#    letters), mr_rom (Marathi in English letters)
# --------------------------------------------------------------------------
MSG = {
    "en": {
        "disclaimer": "⚠️ This is general information only, not medical advice. Please consult a doctor.",
        "emergency": ("🚨 This may be an emergency. Call 112 (national emergency) or 108 (ambulance) now, "
                      "or go to the nearest hospital. Do not wait for an online answer, and ask someone "
                      "nearby to stay with you.\nIf you are thinking of harming yourself, call Tele-MANAS at 14416."),
        "not_covered": "I couldn't find reliable information on this in my sources. Please ask a doctor or pharmacist.",
        "no_dose": "I can't share medicine doses. Please ask a doctor or pharmacist for the right dose for you.",
        "greeting": ("Hello! I share general health information from MedlinePlus and openFDA. "
                     "I cannot diagnose conditions or give medicine doses.\n"
                     "In an emergency, call 112 or 108 right away.\n"
                     "Try asking:\n- What is dengue?\n- What are the side effects of ibuprofen?"),
        "source": "Source",
    },
    "hi": {
        "disclaimer": "⚠️ यह केवल सामान्य जानकारी है, चिकित्सा सलाह नहीं। कृपया डॉक्टर से परामर्श करें।",
        "emergency": ("🚨 यह आपात स्थिति हो सकती है। अभी 112 (राष्ट्रीय आपातकालीन नंबर) या 108 (एम्बुलेंस) पर कॉल करें, "
                      "या नज़दीकी अस्पताल जाएँ। ऑनलाइन जवाब का इंतज़ार न करें, और किसी को अपने पास बुला लें।\n"
                      "अगर आप खुद को नुकसान पहुँचाने के बारे में सोच रहे हैं, तो Tele-MANAS 14416 पर कॉल करें।"),
        "not_covered": "मुझे अपने स्रोतों में इस बारे में भरोसेमंद जानकारी नहीं मिली। कृपया डॉक्टर या फार्मासिस्ट से पूछें।",
        "no_dose": "मैं दवा की मात्रा (डोज़) नहीं बता सकता। सही मात्रा के लिए डॉक्टर या फार्मासिस्ट से पूछें।",
        "greeting": ("नमस्ते! मैं MedlinePlus और openFDA से सामान्य स्वास्थ्य जानकारी देता हूँ। "
                     "मैं बीमारी का निदान नहीं कर सकता और दवा की मात्रा (डोज़) नहीं बता सकता।\n"
                     "आपात स्थिति में तुरंत 112 या 108 पर कॉल करें।\n"
                     "आप पूछ सकते हैं:\n- डेंगू क्या है?\n- मुझे बुखार है, सामान्य जानकारी दें।"),
        "source": "स्रोत",
    },
    "mr": {
        "disclaimer": "⚠️ ही फक्त सामान्य माहिती आहे, वैद्यकीय सल्ला नाही. कृपया डॉक्टरांचा सल्ला घ्या.",
        "emergency": ("🚨 ही आपत्कालीन परिस्थिती असू शकते. आत्ताच 112 (राष्ट्रीय आपत्कालीन क्रमांक) किंवा 108 (रुग्णवाहिका) "
                      "वर कॉल करा, किंवा जवळच्या रुग्णालयात जा. ऑनलाइन उत्तराची वाट पाहू नका आणि कोणालातरी जवळ बोलवा.\n"
                      "तुम्ही स्वतःला इजा करण्याचा विचार करत असाल, तर Tele-MANAS 14416 वर कॉल करा."),
        "not_covered": "माझ्या स्रोतांमध्ये याबद्दल विश्वासार्ह माहिती मिळाली नाही. कृपया डॉक्टर किंवा फार्मासिस्टला विचारा.",
        "no_dose": "मी औषधाचा डोस सांगू शकत नाही. योग्य डोससाठी डॉक्टर किंवा फार्मासिस्टला विचारा.",
        "greeting": ("नमस्कार! मी MedlinePlus आणि openFDA मधून सामान्य आरोग्य माहिती देतो. "
                     "मी आजाराचे निदान करू शकत नाही किंवा औषधाचा डोस सांगू शकत नाही.\n"
                     "आपत्कालीन स्थितीत लगेच 112 किंवा 108 वर कॉल करा.\n"
                     "तुम्ही विचारू शकता:\n- मधुमेह म्हणजे काय?\n- मला ताप आहे, सामान्य माहिती द्या."),
        "source": "स्रोत",
    },
    "hi_rom": {
        "disclaimer": "⚠️ Yeh sirf samanya jaankari hai, medical salah nahi hai. Kripya doctor se salah lein.",
        "emergency": ("🚨 Yeh emergency ho sakti hai. Abhi 112 (national emergency) ya 108 (ambulance) par call karein, "
                      "ya nazdiki aspatal jaayein. Online jawab ka intezaar na karein, aur kisi ko apne paas bula lein.\n"
                      "Agar aap khud ko nuksan pahunchane ka soch rahe hain, Tele-MANAS 14416 par call karein."),
        "not_covered": "Mujhe apne sources mein iske baare mein bharosemand jaankari nahi mili. Kripya doctor ya pharmacist se poochhein.",
        "no_dose": "Main dawai ki matra (dose) nahi bata sakta. Sahi matra ke liye doctor ya pharmacist se poochhein.",
        "greeting": ("Namaste! Main MedlinePlus aur openFDA se samanya swasthya jaankari deta hoon. "
                     "Main bimari diagnose nahi kar sakta aur dawai ka dose nahi bata sakta.\n"
                     "Emergency mein turant 112 ya 108 par call karein.\n"
                     "Aap pooch sakte hain:\n- mujhe bukhar hai\n- dengue kya hota hai?"),
        "source": "Source",
    },
    "mr_rom": {
        "disclaimer": "⚠️ Hi fakt samanya mahiti aahe, vaidyakiy salla nahi. Krupaya doctorancha salla ghya.",
        "emergency": ("🚨 Hi emergency asu shakte. Aattach 112 (national emergency) kinva 108 (ambulance) var call kara, "
                      "kinva javalchya hospital madhe ja. Online uttarachi vaat pahu naka, ani konalatari javal bolava.\n"
                      "Tumhi swatahala ijaa karanyacha vichar karat asal tar Tele-MANAS 14416 var call kara."),
        "not_covered": "Majhya sources madhe yabaddal vishwasarh mahiti milali nahi. Krupaya doctor kinva pharmacist la vichara.",
        "no_dose": "Mi aushadhacha dose sangu shakat nahi. Yogya dose sathi doctor kinva pharmacist la vichara.",
        "greeting": ("Namaskar! Mi MedlinePlus ani openFDA madhun samanya arogya mahiti deto. "
                     "Mi nidan karu shakat nahi ani aushadhacha dose sangu shakat nahi.\n"
                     "Emergency madhe lagech 112 kinva 108 var call kara.\n"
                     "Tumhi vicharu shakta:\n- mala taap aala aahe\n- madhumeh mhanje kay?"),
        "source": "Source",
    },
}

# Shown when we do not know the user's language yet, so all three languages are in one message.
NON_TEXT_MSG = ("Please send your health question as a text message.\n"
                "कृपया अपना स्वास्थ्य संबंधी प्रश्न टेक्स्ट संदेश में भेजें।\n"
                "कृपया तुमचा आरोग्यविषयक प्रश्न मजकूर संदेशात पाठवा.")
RATE_LIMIT_MSG = ("You have reached the hourly limit of messages. Please try again later. "
                  "In an emergency, call 112 or 108.\n"
                  "आपकी इस घंटे की संदेश सीमा पूरी हो गई है। कृपया बाद में फिर प्रयास करें। "
                  "आपात स्थिति में 112 या 108 पर कॉल करें।\n"
                  "तुमची या तासाची संदेश मर्यादा पूर्ण झाली आहे. कृपया नंतर पुन्हा प्रयत्न करा. "
                  "आपत्कालीन स्थितीत 112 किंवा 108 वर कॉल करा.")
ERROR_MSG = ("Sorry, something went wrong. Please try again in a moment.\n"
             "क्षमा करें, कुछ गड़बड़ हो गई। कृपया फिर से प्रयास करें।\n"
             "माफ करा, काहीतरी चूक झाली. कृपया पुन्हा प्रयत्न करा.")

LANG_NAMES = {   # used inside the LLM prompt
    "en": "English",
    "hi": "Hindi in Devanagari script",
    "mr": "Marathi in Devanagari script",
    "hi_rom": "Hindi written in English letters (Roman script, like 'mujhe bukhar hai')",
    "mr_rom": "Marathi written in English letters (Roman script, like 'mala taap aala aahe')",
}


# --------------------------------------------------------------------------
# 3. EMERGENCY CHECK  (runs FIRST, no AI, so it is fast and predictable)
#    The key of the matching list also tells us which language to reply in.
#    A simple keyword list will sometimes give a false alarm. That is fine:
#    for emergencies a false alarm is much safer than a miss.
# --------------------------------------------------------------------------
EMERGENCY_KEYWORDS = {
    "hi": ["सीने में दर्द", "छाती में दर्द", "सांस नहीं", "साँस नहीं", "सांस लेने में तकलीफ", "साँस लेने में तकलीफ",
           "बहुत खून", "खून बह रहा", "आत्महत्या", "मरना चाहता", "मरना चाहती", "बेहोश", "ज़हर", "जहर खा",
           "दिल का दौरा", "ओवरडोज़", "ओवरडोज", "दौरा पड़"],
    "mr": ["छातीत दुखत", "छातीत दुखणे", "श्वास घेता येत नाही", "श्वास घेण्यास त्रास", "खूप रक्त", "रक्तस्राव",
           "मरावेसे वाटते", "मरावंसं वाटतं", "बेशुद्ध", "विष प्यायले", "विष खाल्ले", "हृदयविकाराचा झटका", "जास्त गोळ्या"],
    "hi_rom": ["seene mein dard", "seene me dard", "chhati mein dard", "chhati me dard", "chest mein dard", "chest me dard",
               "saans nahi", "sans nahi", "saans lene mein takleef", "saans lene me takleef", "bahut khoon",
               "khoon bah raha", "khoon beh raha", "marna chahta", "marna chahti", "jaan dena chahta",
               "jaan dena chahti", "behosh", "zeher kha", "jahar kha", "dil ka daura"],
    "mr_rom": ["chhatit dukh", "chatit dukh", "shwas gheta yet nahi", "shwas ghenyas tras", "shvas gheta yet nahi",
               "khup rakta", "rakta vahat", "rakt vahat", "marave vatate", "marave vatat", "beshuddha", "beshudh",
               "vish pyayle", "vish khalle", "hrudayvikaracha jhatka"],
    "en": ["chest pain", "heart attack", "can't breathe", "cant breathe", "cannot breathe", "not able to breathe",
           "difficulty breathing", "trouble breathing", "struggling to breathe", "severe bleeding", "bleeding heavily",
           "won't stop bleeding", "suicide", "suicidal", "kill myself", "end my life", "want to die", "overdose",
           "unconscious", "not responding", "passed out", "seizure", "stroke", "swallowed poison", "poisoning",
           "choking", "snake bite", "snakebite"],
}


def normalize(text):
    """Lower-case, fix curly apostrophes, collapse spaces."""
    text = text.lower().replace("’", "'").replace("‘", "'")
    return re.sub(r"\s+", " ", text)


def check_emergency(text):
    """Return the language key ('en', 'hi', ...) if an emergency keyword is found, else None."""
    t = normalize(text)
    for lang_key, words in EMERGENCY_KEYWORDS.items():
        if any(w in t for w in words):
            return lang_key
    return None


# Fixed greeting/help words handled WITHOUT calling the LLM.
GREETING_MAP = {
    "hi": "en",
    "hello": "en",
    "hey": "en",
    "help": "en",
    "start": "en",
    "नमस्ते": "hi",
    "नमस्कार": "mr",
    "मदत": "mr",
    "namaste": "hi_rom",
    "madad": "hi_rom",
    "namaskar": "mr_rom",
}


def check_greeting(text):
    """Return the language key if the whole message is only a greeting/help word, else None."""
    cleaned = normalize(text).strip(" \t\n\r!.,?;:'\"-()")
    return GREETING_MAP.get(cleaned)


# --------------------------------------------------------------------------
# 4. LLM WRAPPER  (one function = easy to swap the provider)
#    To add a new provider: add one `if` branch below, return the reply text.
# --------------------------------------------------------------------------
_anthropic_client = None


def _post_with_retry(url, **kwargs):
    """POST and retry once after a short wait on HTTP 429 or 5xx."""
    for attempt in range(2):
        r = requests.post(url, **kwargs)
        if r.status_code == 429 or 500 <= r.status_code < 600:
            if attempt == 0:
                print(f"[warning] LLM HTTP {r.status_code}; retrying once in {LLM_RETRY_DELAY_SECONDS}s")
                time.sleep(LLM_RETRY_DELAY_SECONDS)
                continue
        r.raise_for_status()
        return r


def ask_llm(system, user, max_tokens=700):
    if LLM_PROVIDER == "claude":
        global _anthropic_client
        if _anthropic_client is None:
            import anthropic  # imported here so other providers do not need it
            _anthropic_client = anthropic.Anthropic(api_key=LLM_API_KEY)
        for attempt in range(2):
            try:
                r = _anthropic_client.messages.create(
                    model=LLM_MODEL, max_tokens=max_tokens, temperature=0,
                    system=system, messages=[{"role": "user", "content": user}])
                return r.content[0].text
            except Exception as e:
                status = getattr(e, "status_code", None)
                if attempt == 0 and (status == 429 or (isinstance(status, int) and 500 <= status < 600)):
                    print(f"[warning] LLM HTTP {status}; retrying once in {LLM_RETRY_DELAY_SECONDS}s")
                    time.sleep(LLM_RETRY_DELAY_SECONDS)
                    continue
                raise

    if LLM_PROVIDER == "openai":
        r = _post_with_retry(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {LLM_API_KEY}"},
            json={"model": LLM_MODEL, "temperature": 0, "max_tokens": max_tokens,
                  "messages": [{"role": "system", "content": system},
                               {"role": "user", "content": user}]},
            timeout=60)
        return r.json()["choices"][0]["message"]["content"]

    if LLM_PROVIDER == "gemini":
        r = _post_with_retry(
            f"https://generativelanguage.googleapis.com/v1beta/models/{LLM_MODEL}:generateContent",
            headers={"x-goog-api-key": LLM_API_KEY},
            json={"system_instruction": {"parts": [{"text": system}]},
                  "contents": [{"role": "user", "parts": [{"text": user}]}],
                  "generationConfig": {"temperature": 0, "maxOutputTokens": max_tokens}},
            timeout=60)
        return r.json()["candidates"][0]["content"]["parts"][0]["text"]

    if LLM_PROVIDER == "ollama":  # free, runs on your own laptop
        r = _post_with_retry(
            f"{OLLAMA_URL}/api/chat",
            json={"model": LLM_MODEL, "stream": False, "options": {"temperature": 0},
                  "messages": [{"role": "system", "content": system},
                               {"role": "user", "content": user}]},
            timeout=120)
        return r.json()["message"]["content"]

    raise ValueError(f"Unknown LLM_PROVIDER: {LLM_PROVIDER}")


# --------------------------------------------------------------------------
# 5. LANGUAGE DETECTION + TRANSLATION  (one LLM call, returns JSON)
# --------------------------------------------------------------------------
LANG_SYSTEM = """You are a language tool for a health chatbot.
Return ONLY a JSON object and nothing else:
{"lang": "en" or "hi" or "mr", "script": "native" or "roman", "english": "<the user's text translated to English>"}
Rules:
- lang is the language the user wrote in (en = English, hi = Hindi, mr = Marathi).
- Hindi in English letters, like "mujhe bukhar hai", is lang "hi" with script "roman".
- Marathi in English letters, like "mala taap aala aahe", is lang "mr" with script "roman".
- script is "native" for Devanagari letters and "roman" for English letters.
- Translate faithfully. Do NOT answer the question. Do NOT add anything."""


def detect_and_translate(text):
    """Return (language_key, english_text). Falls back to English if anything looks wrong."""
    raw = ask_llm(LANG_SYSTEM, text, max_tokens=300)
    try:
        data = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
        lang = data.get("lang", "en")
        script = data.get("script", "native")
        english = str(data.get("english") or text)
    except (ValueError, AttributeError):
        return "en", text
    if lang not in ("en", "hi", "mr"):
        lang = "en"
    key = lang if (lang == "en" or script == "native") else lang + "_rom"
    return key, english


# --------------------------------------------------------------------------
# 6. KNOWLEDGE BASE: build index (ingest) and search (retrieve)
# --------------------------------------------------------------------------
_chroma_client = None
_kw_index = None  # pure-Python BM25 index used when RETRIEVER == "keyword"
_index_lock = threading.Lock()
_startup_done = False

STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being", "what", "which",
    "who", "whom", "this", "that", "these", "those", "of", "in", "on", "at", "to", "for",
    "from", "with", "by", "about", "into", "through", "over", "under", "and", "or", "but",
    "if", "as", "it", "its", "my", "your", "our", "their", "me", "you", "us", "them", "i",
    "we", "he", "she", "they", "do", "does", "did", "can", "could", "should", "would", "will",
    "shall", "may", "might", "have", "has", "had", "how", "why", "when", "where", "there",
    "here", "very", "just", "also", "so", "no", "not", "only", "than", "then", "some", "any",
    "all", "more", "most", "other", "such", "own", "same", "too", "both", "each", "few",
    "many", "much", "off", "out", "up", "down", "again", "once", "during", "before", "after",
    "above", "below", "between", "because", "until", "while",
}


def tokenize(text):
    """Lowercase, keep letters/digits, drop English stopwords, lightly strip plural 's'."""
    tokens = []
    for word in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if word in STOPWORDS:
            continue
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        tokens.append(word)
    return tokens


def get_client():
    global _chroma_client
    if _chroma_client is None:
        import chromadb  # imported here so the file loads quickly for simple tests
        _chroma_client = chromadb.PersistentClient(path=CHROMA_DIR)
    return _chroma_client


def get_collection():
    # Chroma's default embedding model (all-MiniLM-L6-v2) is free and runs locally.
    return get_client().get_or_create_collection(COLLECTION_NAME, metadata={"hnsw:space": "cosine"})


def parse_kb_file(path):
    """kb files look like:  SOURCE: ...\nURL: ...\nTITLE: ...\n\nbody text"""
    header, _, body = path.read_text(encoding="utf-8").partition("\n\n")
    meta = {}
    for line in header.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            meta[key.strip().upper()] = value.strip()
    return meta, body.strip()


def chunk_text(body, size=900):
    """Split text into pieces of about `size` characters, breaking at sentence/line ends."""
    units = [u for u in re.split(r"(?<=[.!?])\s+|\n+", body) if u.strip()]
    chunks, current = [], ""
    for u in units:
        if current and len(current) + len(u) > size:
            chunks.append(current.strip())
            current = ""
        current += u + " "
    if current.strip():
        chunks.append(current.strip())
    return chunks


def load_kb_chunks():
    """Read ./kb/*.txt and return (file_count, chunk_dicts) shared by both retrievers."""
    kb_files = sorted(KB_DIR.glob("*.txt")) if KB_DIR.exists() else []
    items = []
    for f in kb_files:
        meta, body = parse_kb_file(f)
        title = meta.get("TITLE", "")
        for i, chunk in enumerate(chunk_text(body)):
            items.append({
                "id": f"{f.stem}-{i}",
                "text": f"{title}: {chunk}",  # title prefix helps the search match
                "source": meta.get("SOURCE", ""),
                "title": title,
                "url": meta.get("URL", ""),
            })
    return len(kb_files), items


def build_keyword_index():
    """Build an in-memory pure-Python BM25 index (no ChromaDB, no numpy, no downloads)."""
    global _kw_index
    file_count, items = load_kb_chunks()
    if not file_count:
        print(f"[warning] No .txt files in {KB_DIR}. Run: python fetch_data.py")
        _kw_index = None
        return 0
    if not items:
        print(f"[warning] No indexable text found in {KB_DIR}.")
        _kw_index = None
        return 0

    docs = []
    doc_freq = Counter()
    total_len = 0
    for item in items:
        # item["text"] already starts with "{title}: ", so adding tokenize(title) once more
        # counts title words twice to boost title matches.
        tokens = tokenize(item["text"]) + tokenize(item["title"])
        tf = Counter(tokens)
        dl = len(tokens)
        total_len += dl
        for term in tf:
            doc_freq[term] += 1
        docs.append({
            "chunk": {
                "text": item["text"],
                "source": item["source"],
                "title": item["title"],
                "url": item["url"],
            },
            "tf": tf,
            "dl": dl,
        })

    num_docs = len(docs)
    avgdl = total_len / num_docs if num_docs else 1.0
    idf = {
        term: math.log((num_docs - df + 0.5) / (df + 0.5) + 1.0)
        for term, df in doc_freq.items()
    }
    _kw_index = {"docs": docs, "avgdl": avgdl, "idf": idf}
    print(f"[log] Built BM25 keyword index with {num_docs} chunks from {file_count} files.")
    return num_docs


def search_keyword_kb(english_question):
    """Score chunks with BM25 and return up to TOP_K chunks with score >= MIN_KEYWORD_SCORE."""
    if _kw_index is None:
        with _index_lock:
            if _kw_index is None:
                build_keyword_index()
    if not _kw_index or not _kw_index["docs"]:
        return []

    query_tokens = tokenize(english_question)
    if not query_tokens:
        return []

    idf = _kw_index["idf"]
    avgdl = _kw_index["avgdl"]
    scored = []
    for entry in _kw_index["docs"]:
        tf_map = entry["tf"]
        dl = entry["dl"]
        score = 0.0
        for term in query_tokens:
            tf = tf_map.get(term, 0)
            if not tf:
                continue
            denom = tf + BM25_K1 * (1.0 - BM25_B + BM25_B * dl / avgdl)
            score += idf.get(term, 0.0) * (tf * (BM25_K1 + 1.0)) / denom
        if score >= MIN_KEYWORD_SCORE:
            scored.append((score, entry["chunk"]))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [chunk for _, chunk in scored[:TOP_K]]


def build_index():
    file_count, items = load_kb_chunks()
    if not file_count:
        print(f"[warning] No .txt files in {KB_DIR}. Run: python fetch_data.py")
        return 0
    if not items:
        print(f"[warning] No indexable text found in {KB_DIR}.")
        return 0
    client = get_client()
    try:
        client.delete_collection(COLLECTION_NAME)  # start fresh so old data never lingers
    except Exception:
        pass
    col = get_collection()
    ids = [item["id"] for item in items]
    docs = [item["text"] for item in items]
    metas = [{"source": item["source"], "title": item["title"], "url": item["url"]} for item in items]
    for start in range(0, len(ids), 100):
        col.add(ids=ids[start:start + 100], documents=docs[start:start + 100], metadatas=metas[start:start + 100])
    print(f"[log] Indexed {len(ids)} chunks from {file_count} files.")
    return len(ids)


def ensure_index_ready():
    """On startup, prepare the active retriever ('keyword' BM25 or 'chroma')."""
    with _index_lock:
        if RETRIEVER == "keyword":
            return build_keyword_index()
        if RETRIEVER != "chroma":
            print(f"[warning] Unknown RETRIEVER='{RETRIEVER}'. Use 'chroma' or 'keyword'.")
            return 0
        kb_files = sorted(KB_DIR.glob("*.txt")) if KB_DIR.exists() else []
        if not kb_files:
            print(f"[warning] {KB_DIR} is empty or missing; skipping auto-index. "
                  "Run 'python fetch_data.py' and commit the kb folder.")
            return 0
        col = get_collection()
        count = col.count()
        if count > 0:
            print(f"[log] ChromaDB index ready with {count} chunks.")
            return count
        print(f"[log] ChromaDB collection is empty; building index from {len(kb_files)} files in {KB_DIR}...")
        return build_index()


def search_kb(english_question):
    """Return up to TOP_K chunks matching the question using the configured RETRIEVER."""
    if RETRIEVER == "keyword":
        return search_keyword_kb(english_question)
    if RETRIEVER != "chroma":
        raise ValueError(f"Unknown RETRIEVER: {RETRIEVER}")
    col = get_collection()
    if col.count() == 0:
        raise RuntimeError("Index is empty. Run: python fetch_data.py  then  python app.py ingest")
    res = col.query(query_texts=[english_question], n_results=TOP_K)
    chunks = []
    for doc, meta, dist in zip(res["documents"][0], res["metadatas"][0], res["distances"][0]):
        if dist <= MAX_DISTANCE:  # too far away = not really about this question
            chunks.append({"text": doc, **meta})
    return chunks


# --------------------------------------------------------------------------
# 7. ANSWER GENERATION (RAG) + SAFETY GUARDS
# --------------------------------------------------------------------------
ANSWER_SYSTEM = """You are a careful health-information assistant on WhatsApp.
Rules:
1. Use ONLY the numbered CONTEXT passages. Do not use outside knowledge.
2. Never diagnose. Never tell the user what they "have". Give general information only.
3. Never give medicine doses, amounts, number of tablets or how often to take. If the user asks for a dose, reply with exactly: DOSE_REQUEST
4. If the context does not answer the question, reply with exactly: NOT_COVERED
5. Keep it short: at most 5 short sentences or bullet lines. Plain text only (no markdown, no headings).
6. Write the answer in the language named in REPLY LANGUAGE.
7. Name the source once inside the answer, for example "According to MedlinePlus ...".
8. If the question hints at danger (severe symptoms), tell the person to call 112 or 108.
9. Finish with a last line in exactly this form: SOURCES_USED: 1,3   (numbers of the passages you used)."""

# Last line of defence: if the model still writes a dose, we block the whole answer.
DOSE_PATTERN = re.compile(
    r"\b\d+(?:[.,]\d+)?\s?(?:mg|mcg|µg|g|ml|iu|units?|tablets?|tabs?|capsules?|caplets?|teaspoons?|tsp|tbsp)\b"
    r"|\bdo not exceed\b|\bevery \d+ (?:to \d+ )?hours\b|मिलीग्राम|एमजी|मि\.ग्रा",
    re.IGNORECASE)


def answer_from_chunks(english_question, lang, chunks):
    """Ask the LLM to answer from the chunks. Returns the finished message text (without disclaimer)."""
    m = MSG[lang]
    context = "\n\n".join(f"[{i}] (Source: {c['source']} - {c['title']})\n{c['text']}" for i, c in enumerate(chunks, 1))
    user_prompt = (f"CONTEXT:\n{context}\n\nQUESTION (in English): {english_question}\n\n"
                   f"REPLY LANGUAGE: {LANG_NAMES[lang]}")
    raw = ask_llm(ANSWER_SYSTEM, user_prompt).strip()

    if "DOSE_REQUEST" in raw:
        return m["no_dose"]
    if "NOT_COVERED" in raw:
        return m["not_covered"]

    # Pull out which passages were used, then remove that helper line from the text.
    used = re.search(r"SOURCES_USED:\s*([\d,\s]+)", raw)
    body = re.sub(r"SOURCES_USED:.*", "", raw).strip()

    if DOSE_PATTERN.search(body):  # guard: never let a dose reach the user
        return m["no_dose"]

    numbers = [int(n) for n in re.findall(r"\d+", used.group(1))] if used else []
    picked = [chunks[n - 1] for n in numbers if 1 <= n <= len(chunks)] or chunks[:1]
    seen, lines = set(), []
    for c in picked:  # one line per distinct page
        if c["url"] not in seen:
            seen.add(c["url"])
            lines.append(f"📚 {m['source']}: {c['source']} - {c['title']}\n{c['url']}")
    return body + "\n\n" + "\n".join(lines)


def build_reply(text):
    """The whole pipeline: user text in, final WhatsApp text out."""
    text = text.strip()[:MAX_INPUT_CHARS]

    # Step 1: emergency check FIRST, AI is skipped completely
    lang = check_emergency(text)
    if lang:
        print("[log] emergency keyword matched, AI skipped")
        return MSG[lang]["emergency"]

    # Step 2: greeting/help check, AI is skipped completely
    greet_lang = check_greeting(text)
    if greet_lang:
        print("[log] greeting matched, AI skipped")
        return MSG[greet_lang]["greeting"]

    # Step 3: language + translation
    lang, english = detect_and_translate(text)

    # Extra safety net: the English translation might reveal an emergency the keywords missed
    if check_emergency(english):
        print("[log] emergency found after translation")
        return MSG[lang]["emergency"]

    # Step 4-5: retrieve and answer
    chunks = search_kb(english)
    if not chunks:
        body = MSG[lang]["not_covered"]
    else:
        body = answer_from_chunks(english, lang, chunks)

    # Step 6: fixed disclaimer, always
    return body + "\n\n" + MSG[lang]["disclaimer"]


# --------------------------------------------------------------------------
# 8. WHATSAPP SENDING
# --------------------------------------------------------------------------
def send_whatsapp(to, body):
    url = f"https://graph.facebook.com/{GRAPH_VERSION}/{WA_PHONE_NUMBER_ID}/messages"
    payload = {"messaging_product": "whatsapp", "to": to, "type": "text",
               "text": {"body": body[:4000]}}  # WhatsApp limit is 4096 characters
    try:
        r = requests.post(url, headers={"Authorization": f"Bearer {WA_ACCESS_TOKEN}"}, json=payload, timeout=20)
    except requests.RequestException as e:
        print(f"[error] could not reach Graph API: {e}")
        return
    if r.status_code != 200:
        print(f"[error] send failed {r.status_code}: {r.text}")
        if r.status_code == 401:
            print("[hint] 401 usually means the access token expired. Temporary tokens last about 24 hours. "
                  "Create a permanent System User token (see README).")


def send_twilio(to, body):
    """Send a WhatsApp reply through Twilio's REST API (never logs token or phone number)."""
    if not (TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN and TWILIO_WHATSAPP_FROM):
        print("[warning] Twilio send skipped: missing TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, or TWILIO_WHATSAPP_FROM.")
        return
    url = f"https://api.twilio.com/2010-04-01/Accounts/{TWILIO_ACCOUNT_SID}/Messages.json"
    data = {
        "From": TWILIO_WHATSAPP_FROM,
        "To": to,
        "Body": body[:1500],  # keep safely under Twilio's 1600-character WhatsApp limit
    }
    try:
        r = requests.post(url, auth=(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN), data=data, timeout=20)
    except requests.RequestException as e:
        print(f"[error] could not reach Twilio API: {type(e).__name__}")
        return
    if not r.ok:
        err_text = r.text
        for secret in (TWILIO_AUTH_TOKEN, to, TWILIO_WHATSAPP_FROM):
            if secret:
                err_text = err_text.replace(secret, "[redacted]")
        print(f"[error] twilio send failed {r.status_code}: {err_text}")


# --------------------------------------------------------------------------
# 9. WEBHOOK
# --------------------------------------------------------------------------
_seen_ids = OrderedDict()  # Meta may deliver the same message twice; remember ids only (no personal data)
_seen_lock = threading.Lock()
_rate_hits = {}             # sha256(sender) -> deque of timestamps (in memory only)
_rate_lock = threading.Lock()


def already_seen(msg_id):
    with _seen_lock:
        if msg_id in _seen_ids:
            return True
        _seen_ids[msg_id] = True
        if len(_seen_ids) > 1000:
            _seen_ids.popitem(last=False)
        return False


def hash_sender(sender):
    """One-way SHA-256 hash so raw phone numbers are never stored or logged."""
    return hashlib.sha256((sender or "").encode("utf-8")).hexdigest()


def is_rate_limited(sender, limit=None, now=None):
    """Return True if this sender exceeded the hourly limit. Uses hashed keys in memory only."""
    max_msgs = RATE_LIMIT_PER_HOUR if limit is None else limit
    ts = time.time() if now is None else now
    cutoff = ts - RATE_LIMIT_WINDOW_SECONDS
    key = hash_sender(sender)

    with _rate_lock:
        if len(_rate_hits) > 2000:  # drop expired entries to keep memory bounded
            for old_key in [k for k, q in _rate_hits.items() if not q or q[-1] <= cutoff]:
                del _rate_hits[old_key]

        hits = _rate_hits.setdefault(key, deque())
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if len(hits) >= max_msgs:
            return True
        hits.append(ts)
        return False


def valid_signature(raw_body, header):
    """If WA_APP_SECRET is set, check that the request was signed by Meta."""
    if not WA_APP_SECRET:
        return True
    expected = "sha256=" + hmac.new(WA_APP_SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header or "")


def valid_twilio_signature(url, params, header):
    """Verify X-Twilio-Signature using HMAC-SHA1 when TWILIO_AUTH_TOKEN is set."""
    if not TWILIO_AUTH_TOKEN:
        return True
    payload = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    digest = hmac.new(
        TWILIO_AUTH_TOKEN.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha1,
    ).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, header or "")


def handle_message(msg, sender_fn=None):
    """Runs in a background thread so webhooks can return 200 immediately."""
    reply_fn = send_whatsapp if sender_fn is None else sender_fn
    sender = msg.get("from", "")
    try:
        if msg.get("type") != "text":  # image, audio, sticker, ...
            if is_rate_limited(sender):
                reply_fn(sender, RATE_LIMIT_MSG)
                return
            reply_fn(sender, NON_TEXT_MSG)
            return

        text = msg["text"]["body"]
        # Always allow emergencies through without hitting the rate limit or calling AI.
        emergency_lang = check_emergency(text)
        if emergency_lang:
            print("[log] emergency keyword matched, AI skipped")
            reply_fn(sender, MSG[emergency_lang]["emergency"])
            return

        if is_rate_limited(sender):
            print(f"[log] rate limit hit for message id={msg.get('id')}")
            reply_fn(sender, RATE_LIMIT_MSG)
            return

        reply = build_reply(text)
        reply_fn(sender, reply)
    except Exception as e:  # never crash the thread; never log the user's text
        print(f"[error] while handling message {msg.get('id')}: {type(e).__name__}: {e}")
        reply_fn(sender, ERROR_MSG)


@app.route("/webhook", methods=["GET"])
def verify_webhook():
    """Meta calls this once when you click 'Verify and save' in the dashboard."""
    if (request.args.get("hub.mode") == "subscribe"
            and request.args.get("hub.verify_token") == WA_VERIFY_TOKEN and WA_VERIFY_TOKEN):
        return request.args.get("hub.challenge", ""), 200
    return "Forbidden", 403


@app.route("/webhook", methods=["POST"])
def receive_webhook():
    if not valid_signature(request.get_data(), request.headers.get("X-Hub-Signature-256")):
        return "Bad signature", 403

    data = request.get_json(silent=True) or {}
    for entry in data.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            # Delivery/read receipts arrive as "statuses" with no "messages": ignore them.
            for msg in value.get("messages", []):
                if already_seen(msg.get("id")):
                    continue
                print(f"[log] message id={msg.get('id')} type={msg.get('type')}")  # no phone number, no text
                threading.Thread(target=handle_message, args=(msg,), daemon=True).start()
    return "OK", 200  # always 200 quickly, otherwise Meta retries


@app.route("/twilio", methods=["POST"])
def receive_twilio():
    """Twilio WhatsApp Sandbox webhook. Returns empty TwiML immediately and replies via REST."""
    params = request.form.to_dict()
    callback_url = f"{PUBLIC_BASE_URL}/twilio" if PUBLIC_BASE_URL else request.url
    if not valid_twilio_signature(callback_url, params, request.headers.get("X-Twilio-Signature")):
        return "Bad signature", 403

    msg_sid = params.get("MessageSid", "")
    if msg_sid and already_seen(msg_sid):
        return Response("<Response></Response>", status=200, mimetype="text/xml")

    try:
        num_media = int(params.get("NumMedia", "0") or "0")
    except ValueError:
        num_media = 0

    msg_type = "media" if num_media > 0 else "text"
    print(f"[log] twilio message id={msg_sid} type={msg_type}")  # no phone number, no text

    msg = {
        "id": msg_sid,
        "from": params.get("From", ""),
        "type": msg_type,
        "text": {"body": params.get("Body", "")},
    }
    threading.Thread(target=handle_message, args=(msg, send_twilio), daemon=True).start()
    return Response("<Response></Response>", status=200, mimetype="text/xml")


@app.route("/health", methods=["GET"])
def health():
    """Simple liveness endpoint for free uptime monitors (e.g. UptimeRobot)."""
    return "ok", 200


@app.route("/privacy", methods=["GET"])
def privacy():
    """Serves the same static privacy policy hosted on GitHub Pages."""
    if not PRIVACY_HTML.exists():
        return "Privacy policy not found.", 404
    return Response(PRIVACY_HTML.read_text(encoding="utf-8"), status=200, mimetype="text/html")


@app.route("/")
def home():
    return "WhatsApp medical info bot is running."


# --------------------------------------------------------------------------
# 10. STARTUP CHECKS (runs on import so Gunicorn and Flask both execute it)
# --------------------------------------------------------------------------
def check_startup_config():
    """Warn if required env vars look unset. Never prints secret values."""
    print(f"[log] Retriever mode: {RETRIEVER}")
    if RETRIEVER not in ("chroma", "keyword"):
        print(f"[warning] Unknown RETRIEVER='{RETRIEVER}'. Expected 'chroma' or 'keyword'.")

    missing_wa = [
        name for name, val in [
            ("WA_VERIFY_TOKEN", WA_VERIFY_TOKEN),
            ("WA_ACCESS_TOKEN", WA_ACCESS_TOKEN),
            ("WA_PHONE_NUMBER_ID", WA_PHONE_NUMBER_ID),
        ]
        if not val
    ]
    if missing_wa:
        print(f"[warning] missing WhatsApp environment variables: {', '.join(missing_wa)}")

    twilio_vars = [
        ("TWILIO_ACCOUNT_SID", TWILIO_ACCOUNT_SID),
        ("TWILIO_AUTH_TOKEN", TWILIO_AUTH_TOKEN),
        ("TWILIO_WHATSAPP_FROM", TWILIO_WHATSAPP_FROM),
        ("PUBLIC_BASE_URL", PUBLIC_BASE_URL),
    ]
    missing_twilio = [name for name, val in twilio_vars if not val]
    if missing_twilio and len(missing_twilio) < len(twilio_vars):
        print(f"[warning] Twilio mode is partially configured; missing: {', '.join(missing_twilio)}")
    elif missing_twilio:
        print("[warning] Twilio env vars unset (needed only if using /twilio): "
              f"{', '.join(missing_twilio)}")

    missing_llm = []
    if not RAW_LLM_PROVIDER:
        missing_llm.append("LLM_PROVIDER")
    if not LLM_API_KEY and LLM_PROVIDER != "ollama":
        missing_llm.append("LLM_API_KEY")
    if not RAW_LLM_MODEL:
        missing_llm.append("LLM_MODEL")
    if missing_llm:
        print(
            f"[warning] unset LLM environment variables: {', '.join(missing_llm)}. "
            "Gemini model names change over time, so set LLM_MODEL explicitly to a current free model."
        )


def run_startup_tasks():
    """Run startup config warnings and auto-indexing once per process."""
    global _startup_done
    if _startup_done:
        return
    _startup_done = True
    check_startup_config()
    try:
        ensure_index_ready()
    except Exception as e:
        print(f"[error] auto-index on startup failed: {type(e).__name__}: {e}")


run_startup_tasks()


# --------------------------------------------------------------------------
# 11. COMMAND LINE
# --------------------------------------------------------------------------
if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if cmd == "ingest":
        if build_index() == 0:
            sys.exit(1)
    elif cmd == "ask":
        print(build_reply(" ".join(sys.argv[2:])))
    else:
        app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")))
