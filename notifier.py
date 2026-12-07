"""Envio de mensajes a Telegram.

  notify(texto)  no bloquea: encola el mensaje y vuelve (sirve desde codigo sincrono).
  send(texto)    async: espera a que se envie (aviso de arranque de main.py).

Sin TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID funciona en modo DRY-RUN: solo escribe en el log.
Nunca lanza excepciones (un fallo de Telegram no debe tumbar el bot) ni escribe el token en el log.
"""
import asyncio
import logging
import re
import time
from collections import deque

import httpx

from config import cfg

log = logging.getLogger("notifier")

MAX_LEN = 4000   # Telegram admite 4096 caracteres por mensaje
TRIES = 3        # intentos por mensaje
GAP = 1.0        # s entre mensajes seguidos de la cola (Telegram: ~1 msg/s por chat)

_client = None
_queue = None
_worker = None
_stamps: deque = deque()   # cuando se aceptaron los ultimos mensajes (freno anti-spam global)

# Etiquetas HTML que el bot usa a proposito. Cualquier otro <, > o & se escapa (Telegram da error con ellos).
_TAGS = re.compile(r'(</?(?:b|i|u|s|em|strong|code|pre)>|<a href="[^"]*">|</a>)')


def _clean(x) -> str:
    """Quita el token de cualquier texto que vaya al log."""
    s = str(x)
    return s.replace(cfg.token, "***") if cfg.token else s


def _html(text: str) -> str:
    out = []
    for i, part in enumerate(_TAGS.split(text)):   # posiciones impares = etiquetas permitidas
        out.append(part if i % 2 else part.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    return "".join(out)


def _parts(text: str):
    """Trocea por lineas si el mensaje supera el limite de Telegram."""
    if len(text) <= MAX_LEN:
        return [text]
    parts, cur = [], ""
    for line in text.split("\n"):
        if cur and len(cur) + len(line) + 1 > MAX_LEN:
            parts.append(cur)
            cur = ""
        cur = f"{cur}\n{line}" if cur else line
        while len(cur) > MAX_LEN:
            parts.append(cur[:MAX_LEN])
            cur = cur[MAX_LEN:]
    if cur:
        parts.append(cur)
    return parts


def _hint(code: int, desc: str) -> str:
    d = desc.lower()
    if code == 401:
        return " -> el TOKEN es incorrecto: copia otra vez el de @BotFather en TELEGRAM_BOT_TOKEN"
    if code == 404:
        return " -> el TOKEN tiene formato invalido (debe ser tipo 123456789:AAxxxx, sin comillas)"
    if code == 403:
        return " -> el bot no puede escribirte: abre tu bot en Telegram y pulsa /start (si es un grupo, anadelo)"
    if code == 400 and "chat not found" in d:
        return " -> TELEGRAM_CHAT_ID incorrecto, o todavia no has pulsado /start en tu bot"
    return ""


async def _post(text: str, html: bool):
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=10)
    payload = {"chat_id": cfg.chat_id, "text": text, "disable_web_page_preview": True}
    if html:
        payload["parse_mode"] = "HTML"
    r = await _client.post(f"https://api.telegram.org/bot{cfg.token}/sendMessage", json=payload)
    try:
        body = r.json()
    except Exception:
        body = {}
    return r.status_code, (body if isinstance(body, dict) else {})


async def _send_part(text: str) -> bool:
    html, payload = True, _html(text)
    for attempt in range(1, TRIES + 1):
        try:
            code, body = await _post(payload, html)
        except Exception as e:   # sin red, timeout...
            log.warning("Telegram: fallo de red (%s: %s) intento %d/%d",
                        type(e).__name__, _clean(e), attempt, TRIES)
            await asyncio.sleep(2 * attempt)
            continue
        if code == 200:
            return True
        desc = str(body.get("description", ""))
        if code == 429:
            wait = float((body.get("parameters") or {}).get("retry_after", 5))
            log.warning("Telegram: demasiados mensajes, espero %.0fs", wait)
            await asyncio.sleep(min(wait, 30) + 1)
            continue
        if code == 400 and html and "parse entities" in desc.lower():
            log.warning("Telegram no entendio el HTML (%s): reenvio como texto plano", desc)
            html, payload = False, _TAGS.sub("", text)
            continue
        log.error("Telegram HTTP %s: %s%s", code, desc or "sin descripcion", _hint(code, desc))
        return False
    log.error("Telegram: mensaje descartado tras %d intentos", TRIES)
    return False


async def _deliver(text: str) -> bool:
    if not (cfg.token and cfg.chat_id):
        log.info("[DRY-RUN] %s", text.replace("\n", " | "))
        return False
    ok = True
    for part in _parts(text):
        ok = await _send_part(part) and ok
    return ok


def _allow() -> bool:
    """Freno anti-spam global: como mucho MAX_ALERTS_MIN mensajes por minuto."""
    now = time.time()
    while _stamps and _stamps[0] < now - 60:
        _stamps.popleft()
    if len(_stamps) >= max(1, cfg.max_alerts_min):
        return False
    _stamps.append(now)
    return True


async def _run():
    while True:
        text = await _queue.get()
        try:
            await _deliver(text)
        except Exception:
            log.exception("notifier")
        await asyncio.sleep(GAP)


def notify(text: str) -> None:
    """Encola un mensaje y vuelve al instante."""
    global _queue, _worker
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:   # sin bucle asyncio todavia: solo log
        log.info("[sin bucle asyncio] %s", str(text).replace("\n", " | "))
        return
    if not _allow():
        log.warning("freno anti-spam: mensaje descartado (MAX_ALERTS_MIN=%d)", cfg.max_alerts_min)
        return
    if _queue is None:
        _queue = asyncio.Queue()
    if _worker is None or _worker.done():
        _worker = loop.create_task(_run())
    _queue.put_nowait(str(text))


async def send(text: str) -> bool:
    """Envia ahora y espera el resultado (no pasa por el freno anti-spam)."""
    try:
        return await _deliver(text)
    except Exception:
        log.exception("notifier.send")
        return False
