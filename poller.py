"""
Dhan Poller (Client-Id / Client-Secret auth) - Railway compatible
"""

import os
import sys
import time
import json
import logging
import traceback
from typing import Optional, Dict

import requests
from dotenv import load_dotenv


def mask_secret(s: Optional[str], keep: int = 4) -> str:
    if not s:
        return "<MISSING>"
    s = str(s)
    if len(s) <= keep:
        return "*" * len(s)
    return s[:keep] + "..." + "*" * (len(s) - keep - 3)


def trimmed_env(name: str) -> Optional[str]:
    v = os.environ.get(name)
    if v is None:
        return None
    return v.strip().strip('"').strip("'")


# -------------------- Config --------------------

load_dotenv()

LOG_LEVEL = trimmed_env("LOG_LEVEL") or "INFO"
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s — %(message)s"
)
logger = logging.getLogger("dhan-poller")

DHAN_CLIENT_ID = trimmed_env("DHAN_CLIENT_ID")
DHAN_CLIENT_SECRET = trimmed_env("DHAN_CLIENT_SECRET")
POLL_ENDPOINT = trimmed_env("POLL_ENDPOINT") or "https://api.dhan.co/v1/quotes"
POLL_INTERVAL = int(trimmed_env("POLL_INTERVAL") or 60)
SYMBOLS = trimmed_env("SYMBOLS") or "GOLD,SILVER,CRUDEOIL"

TELEGRAM_TOKEN = trimmed_env("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = trimmed_env("TELEGRAM_CHAT_ID")

missing = []
if not DHAN_CLIENT_ID:
    missing.append("DHAN_CLIENT_ID")
if not DHAN_CLIENT_SECRET:
    missing.append("DHAN_CLIENT_SECRET")

if missing:
    logger.error("Missing required env vars: %s", ", ".join(missing))
    sys.exit(2)

logger.info("Starting Dhan poller — Railway compatible. Interval %ds", POLL_INTERVAL)

# -------------------- Telegram --------------------

TELEGRAM_API = "https://api.telegram.org"


def send_telegram(msg: str) -> None:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    try:
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": msg,
            "parse_mode": "HTML",
        }
        r = requests.post(
            f"{TELEGRAM_API}/bot{TELEGRAM_TOKEN}/sendMessage",
            json=payload,
            timeout=10,
        )
        if r.status_code != 200:
            logger.warning("Telegram send failed %s %s", r.status_code, r.text[:200])
    except Exception:
        logger.exception("Failed to send telegram")


# -------------------- Request helpers --------------------

def build_headers() -> Dict[str, str]:
    return {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Client-Id": DHAN_CLIENT_ID,
        "Client-Secret": DHAN_CLIENT_SECRET,
        "User-Agent": "dhan-poller/railway-1.0",
    }


def log_request_debug(method: str, url: str, headers: Dict[str, str], payload=None):
    h = dict(headers)
    if "Client-Secret" in h:
        h["Client-Secret"] = "<REDACTED>"
    if "Client-Id" in h:
        h["Client-Id"] = mask_secret(h["Client-Id"])
    logger.debug("HTTP %s %s", method, url)
    logger.debug("Headers: %s", json.dumps(h))
    if payload:
        logger.debug("Payload: %s", str(payload)[:400])


# -------------------- Poller loop --------------------

MAX_RETRIES = 3
BACKOFF_BASE = 2


def do_poll_once():
    url = POLL_ENDPOINT
    params = {"symbols": SYMBOLS}
    headers = build_headers()
    log_request_debug("GET", url, headers)
    return requests.get(url, headers=headers, params=params, timeout=10)


def handle_response(resp: requests.Response) -> bool:
    code = resp.status_code
    text = resp.text
    if code == 200:
        logger.info("Poll success")
        try:
            data = resp.json()
            logger.info("Received data keys: %s", list(data.keys())[:10])
        except Exception:
            logger.debug("Raw body: %s", text[:1000])
        return True
    elif code == 401:
        logger.warning("Received 401 Unauthorized: %s", text[:200])
        send_telegram(
            f"[Poller] 401 Unauthorized — check DHAN_CLIENT_ID/DHAN_CLIENT_SECRET.\n{text[:400]}"
        )
        return False
    else:
        logger.error("Poll failed %s: %s", code, text[:200])
        send_telegram(f"[Poller] HTTP {code} from API.\n{text[:400]}")
        return False


def poll_loop():
    logger.info("Polling symbols: %s", SYMBOLS)
    while True:
        try:
            attempt = 0
            success = False
            while attempt < MAX_RETRIES:
                attempt += 1
                resp = do_poll_once()
                if resp.status_code == 200:
                    success = True
                    handle_response(resp)
                    break
                handle_response(resp)
                sleep_for = BACKOFF_BASE ** attempt
                logger.info("Retrying in %ds", sleep_for)
                time.sleep(sleep_for)

            time.sleep(POLL_INTERVAL)
        except KeyboardInterrupt:
            sys.exit(0)
        except Exception:
            logger.exception("Unhandled exception")
            send_telegram("[Poller] Crash")
            time.sleep(10)


if __name__ == "__main__":
    send_telegram(f"[Poller] Starting up. Client {mask_secret(DHAN_CLIENT_ID)}")
    poll_loop()
