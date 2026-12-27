"""
fetch_data.py - download and clean free health data into ./kb

Sources (both free, no login):
  1. MedlinePlus Web Service  https://wsearch.nlm.nih.gov/ws/query   -> health topic summaries
  2. openFDA drug label API   https://api.fda.gov/drug/label.json    -> uses, warnings, contraindications,
                                                                         adverse reactions (NO dosage sections)

Every output file starts with a small header so the bot can name its source:
    SOURCE: MedlinePlus (U.S. National Library of Medicine)
    URL: https://medlineplus.gov/fever.html
    TITLE: Fever
    <blank line>
    cleaned text...

Usage:
    python fetch_data.py                   # fetch everything
    python fetch_data.py --only medlineplus
    python fetch_data.py --only openfda
Optional: set OPENFDA_API_KEY in .env for higher limits (free key from open.fda.gov).
"""

import argparse
import html
import os
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import requests
from dotenv import load_dotenv
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

load_dotenv()

KB_DIR = Path("kb")
MEDLINE_URL = "https://wsearch.nlm.nih.gov/ws/query"
FDA_URL = "https://api.fda.gov/drug/label.json"
OPENFDA_API_KEY = os.getenv("OPENFDA_API_KEY", "")
MIN_INTERVAL = 1.0  # seconds between requests (MedlinePlus asks for fewer than 85 requests/minute)

# Health topics to download. Add your own!
TOPICS = [
    "fever", "common cold", "flu", "cough", "sore throat", "headache", "migraine", "diabetes",
    "high blood pressure", "asthma", "dengue fever", "malaria", "typhoid fever", "diarrhea", "dehydration",
    "vomiting", "anemia", "tuberculosis", "COVID-19", "pneumonia", "allergy", "heartburn", "constipation",
    "urinary tract infections", "skin rashes", "back pain", "depression", "anxiety", "food poisoning",
    "jaundice", "chickenpox", "high cholesterol", "thyroid diseases", "kidney stones", "sinusitis",
    "conjunctivitis", "hepatitis A", "iron deficiency anemia", "vitamin D", "obesity",
]

# (name we use in the file, generic name in the US FDA database)
# Note: India says "paracetamol", the US label database says "acetaminophen". Same medicine.
DRUGS = [
    ("paracetamol", "acetaminophen"), ("ibuprofen", "ibuprofen"), ("aspirin", "aspirin"),
    ("amoxicillin", "amoxicillin"), ("azithromycin", "azithromycin"), ("cetirizine", "cetirizine"),
    ("loratadine", "loratadine"), ("metformin", "metformin"), ("omeprazole", "omeprazole"),
    ("pantoprazole", "pantoprazole"), ("ciprofloxacin", "ciprofloxacin"), ("doxycycline", "doxycycline"),
    ("diclofenac", "diclofenac"), ("ondansetron", "ondansetron"), ("salbutamol", "albuterol"),
    ("atorvastatin", "atorvastatin"), ("amlodipine", "amlodipine"),
]

# Only these label sections are kept. dosage_and_administration, dosage_forms_and_strengths and
# overdosage are deliberately NOT in this list, so doses are never stored.
FDA_SECTIONS = [
    ("indications_and_usage", "Uses"),
    ("purpose", "Purpose"),
    ("contraindications", "Contraindications"),
    ("do_not_use", "Do not use if"),
    ("warnings", "Warnings"),
    ("warnings_and_cautions", "Warnings and precautions"),
    ("ask_doctor", "Ask a doctor before use if"),
    ("ask_doctor_or_pharmacist", "Ask a doctor or pharmacist before use if"),
    ("stop_use", "Stop use and ask a doctor if"),
    ("adverse_reactions", "Adverse reactions"),
]

# Second safety net: delete any sentence that looks like a dose.
DOSE_PATTERN = re.compile(
    r"\b\d+(?:[.,]\d+)?\s?(?:mg|mcg|µg|g|ml|iu|units?|tablets?|capsules?|caplets?|teaspoons?|tsp|tbsp)\b"
    r"|\bdo not exceed\b|\bmax(?:imum)? (?:daily )?dose\b|\bevery \d+ (?:to \d+ )?hours\b",
    re.IGNORECASE)


# ---------- helpers ----------
def make_session():
    """HTTP session that retries on 429 / 5xx with growing waits (2s, 4s, 8s ...)."""
    s = requests.Session()
    retry = Retry(total=5, backoff_factor=2, status_forcelist=[429, 500, 502, 503, 504],
                  allowed_methods=["GET"], respect_retry_after_header=True)
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.headers["User-Agent"] = "student-medbot-portfolio/1.0"
    return s


_last_call = 0.0


def polite_get(session, url, params):
    """GET with rate limiting. Returns the response, or None if nothing usable came back."""
    global _last_call
    wait = MIN_INTERVAL - (time.time() - _last_call)
    if wait > 0:
        time.sleep(wait)
    try:
        r = session.get(url, params=params, timeout=30)
    except requests.RequestException as e:
        print(f"  ! request failed: {e}")
        return None
    finally:
        _last_call = time.time()
    if r.status_code == 404:  # openFDA uses 404 for "no results"
        return None
    if not r.ok:
        print(f"  ! HTTP {r.status_code}")
        return None
    return r


def clean_html(text):
    """Turn the HTML-ish text from the APIs into plain text."""
    text = html.unescape(text or "")
    text = re.sub(r"(?i)<\s*li[^>]*>", "\n- ", text)
    text = re.sub(r"(?i)</\s*(p|div|ul|ol|h\d)\s*>|<\s*br\s*/?>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def strip_dosage_sentences(text):
    sentences = re.split(r"(?<=[.!?])\s+|\n", text)
    return "\n".join(s.strip() for s in sentences if s.strip() and not DOSE_PATTERN.search(s))


def slugify(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def write_kb_file(filename, source, url, title, body):
    KB_DIR.mkdir(exist_ok=True)
    (KB_DIR / filename).write_text(f"SOURCE: {source}\nURL: {url}\nTITLE: {title}\n\n{body}\n", encoding="utf-8")
    print(f"  saved kb/{filename}")


# ---------- MedlinePlus ----------
def fetch_medlineplus(session):
    print("== MedlinePlus ==")
    for term in TOPICS:
        print(f"- {term}")
        r = polite_get(session, MEDLINE_URL, {"db": "healthTopics", "term": term, "retmax": 3,
                                              "tool": "student-medbot", "email": "student@example.com"})
        if r is None:
            continue
        try:
            docs = ET.fromstring(r.content).iter("document")
            candidates = []
            for d in docs:
                fields = {c.get("name"): "".join(c.itertext()) for c in d.findall("content")}
                candidates.append((d.get("url"), fields))
        except ET.ParseError:
            print("  ! could not parse XML")
            continue
        if not candidates:
            print("  ! no result")
            continue
        # Prefer the result whose title matches the search term, else the first one.
        best = next((c for c in candidates if term.lower() in clean_html(c[1].get("title", "")).lower()), candidates[0])
        page_url, fields = best
        title = clean_html(fields.get("title", term))
        body = clean_html(fields.get("FullSummary") or fields.get("snippet", ""))
        body = strip_dosage_sentences(body)
        if len(body) < 80:
            print("  ! summary too short, skipped")
            continue
        write_kb_file(f"medlineplus_{slugify(term)}.txt", "MedlinePlus (U.S. National Library of Medicine)",
                      page_url, title, body)


# ---------- openFDA ----------
def fetch_openfda(session):
    print("== openFDA drug labels ==")
    for name, generic in DRUGS:
        print(f"- {name} ({generic})")
        params = {"search": f'openfda.generic_name:"{generic}"', "limit": 5}
        if OPENFDA_API_KEY:
            params["api_key"] = OPENFDA_API_KEY
        r = polite_get(session, FDA_URL, params)
        if r is None:
            print("  ! no label found")
            continue
        results = r.json().get("results", [])
        # Labels differ a lot. Choose the one that has the most of the sections we want.
        results.sort(key=lambda lab: sum(1 for key, _ in FDA_SECTIONS if lab.get(key)), reverse=True)
        if not results or not any(results[0].get(key) for key, _ in FDA_SECTIONS):
            print("  ! label has none of the wanted sections")
            continue
        label = results[0]
        parts = []
        for key, heading in FDA_SECTIONS:
            raw = " ".join(label.get(key, []))
            text = strip_dosage_sentences(clean_html(raw))[:3000]
            text = re.sub(r"^(?i:" + re.escape(heading) + r"|warnings|uses|purpose)\s*:?\s*", "", text)
            if text:
                parts.append(f"{heading}:\n{text}")
        if not parts:
            continue
        query_url = f'{FDA_URL}?search=openfda.generic_name:"{generic}"&limit=1'
        write_kb_file(f"openfda_{slugify(name)}.txt", "openFDA drug label (U.S. FDA)", query_url,
                      f"{name.title()} (US generic name: {generic}) - drug label information",
                      "\n\n".join(parts))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Download health data into ./kb")
    ap.add_argument("--only", choices=["medlineplus", "openfda"], help="fetch only one source")
    args = ap.parse_args()
    sess = make_session()
    if args.only != "openfda":
        fetch_medlineplus(sess)
    if args.only != "medlineplus":
        fetch_openfda(sess)
    print("\nDone. Next step: python app.py ingest")
