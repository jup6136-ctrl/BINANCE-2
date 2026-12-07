import asyncio
import json
import logging
import time
from collections import deque

import httpx
import websockets

from config import cfg
from notifier import notify

log = logging.getLogger("core")
# Historial suficiente para cubrir 1h (+margen) sea cual sea SWEEP_SECS.
HIST_LEN = max(400, int(3900 / max(cfg.sweep_secs, 1)))

# Stablecoins / pegged y activos que NO son cripto "de trading": nunca generan senales.
STABLE = {"USDC", "FDUSD", "TUSD", "USDP", "DAI", "BUSD", "EUR", "AEUR", "USDE", "XUSD", "PYUSD",
          "USD1", "EURI", "UST", "RLUSD", "USDS", "USDG", "USDD", "FRAX", "RWUSD", "U"}
# Respaldo por nombre (el filtro principal es exchangeInfo: contractType=PERPETUAL + underlyingType=COIN).
NON_CRYPTO = {"XAU", "XAG", "XPT", "XPD", "XAUT", "PAXG", "TSLA", "NVDA", "AAPL", "MSFT", "AMZN",
              "GOOGL", "META", "MSTR", "COIN", "CRCL", "HOOD", "SPY", "QQQ", "NBIS", "SOXS", "SOXL",
              "TQQQ", "SQQQ", "IWM", "GLD", "SLV", "MSTRB", "NBISB", "CRCLB", "TSLAB", "ANTB",
              "SOXSB", "COINB"}

UNIVERSE = None          # set de simbolos validos (exchangeInfo) o None si aun no se pudo cargar
COINS: dict = {}         # clave "BTCUSDT" (solo futuros perpetuos USDT)
HEALTH = {"mini": time.time(), "agg": time.time()}   # ultimo dato recibido (watchdog)
_warned: set = set()


def ok_symbol(s: str) -> bool:
    if not s.endswith("USDT"):
        return False
    b = s[:-4]
    if not b or not b.isascii() or b in STABLE or b in NON_CRYPTO or b in cfg.blacklist:
        return False
    return UNIVERSE is None or s in UNIVERSE


class Coin:
    __slots__ = ("hist", "price", "q24", "avg_min", "fr", "prem")

    def __init__(self):
        self.hist = deque(maxlen=HIST_LEN)   # (ts, precio, vol24h) cada SWEEP_SECS, >1h
        self.price = 0.0
        self.q24 = 0.0
        self.avg_min = 0.0    # volumen medio por minuto (24h / 1440)
        self.fr = 0.0         # funding en % (lastFundingRate * 100)
        self.prem = 0.0       # prima mark/index en %


def find(base: str):
    for k in (f"{base}USDT", f"1000{base}USDT", f"1000000{base}USDT"):
        if k in COINS:
            return COINS[k]
    return None


def ago(hist, now, secs):
    """Muestra mas reciente con ts <= now-secs; None si no hay o si esta demasiado lejos (huecos)."""
    tgt = now - secs
    tol = max(3 * cfg.sweep_secs, 20)
    for item in reversed(hist):
        if item[0] <= tgt:
            return item if tgt - item[0] <= tol else None
    return None


def clamp(x, lo=0.0, hi=1.0):
    return lo if x < lo else hi if x > hi else x


def fmt(x: float) -> str:
    return f"${x/1e6:,.2f}M" if x >= 1e6 else f"${x/1e3:,.0f}K"


def fp(x: float) -> str:
    """Precio con los decimales justos segun su magnitud."""
    s = f"{x:.1f}" if x >= 1000 else f"{x:.4f}" if x >= 1 else f"{x:.5f}" if x >= 0.01 else f"{x:.8f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def _warn_once(key: str, text: str):
    if key not in _warned:
        _warned.add(key)
        notify(text)


async def refresh_universe(cl: httpx.AsyncClient) -> bool:
    """Carga la lista oficial de perpetuos USDT de CRIPTO. Deja fuera: trimestrales, indices
    (underlyingType=INDEX), contratos TradFi (acciones/ETF/materias primas = TRADIFI_PERPETUAL) y
    los que no estan en TRADING."""
    global UNIVERSE
    try:
        r = await cl.get(cfg.binance_rest_f + "/fapi/v1/exchangeInfo")
    except Exception as e:
        log.warning("exchangeInfo fallo: %s", e)
        return False
    if r.status_code != 200:
        log.error("exchangeInfo HTTP %s: %s", r.status_code, r.text[:200])
        if r.status_code in (403, 451):
            _warn_once("geo", f"⚠️ Binance Futures responde HTTP {r.status_code} (bloqueo por region/IP). "
                              "Sin futuros el bot no puede dar senales: cambia la region del servicio en Railway "
                              "(p. ej. Europa o Singapur).")
        return False
    syms = {s["symbol"] for s in r.json().get("symbols", [])
            if s.get("contractType") == "PERPETUAL" and s.get("quoteAsset") == "USDT"
            and s.get("status") == "TRADING" and s.get("underlyingType", "COIN") == "COIN"}
    if not syms:
        log.error("exchangeInfo sin simbolos validos")
        return False
    UNIVERSE = syms
    for k in [k for k in COINS if k not in syms]:
        del COINS[k]
    log.info("universo: %d perpetuos USDT de cripto", len(syms))
    return True


async def run_ws(url: str, handler):
    backoff = 1
    while True:
        try:
            async with websockets.connect(url, ping_interval=20, ping_timeout=20, max_size=None) as ws:
                log.info("conectado %s", url[:90])
                backoff, first = 1, True
                async for raw in ws:
                    try:
                        if first:
                            first = False
                            log.info("datos recibidos de %s", url[:90])
                        handler(json.loads(raw))
                    except Exception:
                        log.exception("handler")
        except Exception as e:
            log.warning("ws caido (%s). reintento en %ss", e, backoff)
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 60)
