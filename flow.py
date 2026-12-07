"""Flujo de operaciones (aggTrade) y liquidaciones de FUTUROS, solo de las monedas 'calientes'.
signals.py suscribe aqui la moneda que salta en el barrido y lee las medidas con flow_stats().
Este modulo ya NO manda alertas por su cuenta (ballenas, algos y empujes sueltos eran ruido).
"""
import asyncio
import json
import logging
import time
from collections import deque

import websockets

import core
from config import cfg
from core import run_ws

log = logging.getLogger("flow")
WIN = 60   # segundos de operaciones que se conservan por moneda


class Sym:
    __slots__ = ("trades", "t0")

    def __init__(self):
        self.trades = deque()   # (ts, usd, is_buy)
        self.t0 = time.time()   # desde cuando recibimos datos de esta moneda

    def add(self, ts, usd, is_buy):
        self.trades.append((ts, usd, is_buy))
        cut = ts - WIN
        while self.trades and self.trades[0][0] < cut:
            self.trades.popleft()


STATES: dict = {}
_bg: set = set()


class Feed:
    """aggTrade de futuros. Los streams fijos (PINNED) van en la propia URL /market/ws/...;
    el resto se suscribe y desuscribe en vivo con SUBSCRIBE/UNSUBSCRIBE."""

    def __init__(self):
        pins = ["btcusdt"] + [p for p in cfg.pinned if p != "btcusdt"]   # BTC siempre: latido + contexto
        self.pinned = [f"{p}@aggTrade" for p in pins]
        self.subs: dict = {}      # stream -> expiracion (epoch)
        self.ws = None
        self.lock = None
        self.id = 0

    def url(self) -> str:
        return f"{cfg.binance_fws}/market/ws/" + "/".join(self.pinned)

    async def _cmd(self, method, params):
        if not self.ws or not params or self.lock is None:
            return
        async with self.lock:
            self.id += 1
            try:
                await self.ws.send(json.dumps({"method": method, "params": params, "id": self.id}))
            except Exception as e:
                log.warning("cmd %s fallo: %s", method, e)
            await asyncio.sleep(0.15)   # limite 10 msgs/s de control

    def want(self, sym: str, ttl: float):
        stream = f"{sym}@aggTrade"
        if stream in self.pinned:
            return
        new = stream not in self.subs
        self.subs[stream] = max(self.subs.get(stream, 0), time.time() + ttl)
        if new:
            t = asyncio.create_task(self._cmd("SUBSCRIBE", [stream]))
            _bg.add(t)
            t.add_done_callback(_bg.discard)

    async def gc(self):
        while True:
            await asyncio.sleep(30)
            now = time.time()
            dead = [s for s, e in self.subs.items() if e < now]
            for s in dead:
                del self.subs[s]
                STATES.pop(s.split("@")[0].upper(), None)
            if dead:
                await self._cmd("UNSUBSCRIBE", dead)

    async def run(self):
        self.lock = asyncio.Lock()
        backoff = 1
        while True:
            try:
                async with websockets.connect(self.url(), ping_interval=20, ping_timeout=20,
                                              max_size=None) as ws:
                    self.ws, backoff = ws, 1
                    STATES.clear()   # tras reconectar, el historial anterior tiene huecos
                    log.info("feed aggTrade conectado (%d fijos, %d dinamicos)", len(self.pinned), len(self.subs))
                    await self._cmd("SUBSCRIBE", list(self.subs))
                    async for raw in ws:
                        try:
                            m = json.loads(raw)
                            if m.get("e") == "aggTrade":
                                core.HEALTH["agg"] = time.time()
                                on_trade(m)
                            elif "code" in m:
                                log.warning("feed aggTrade respuesta de error: %s", m)
                        except Exception:
                            log.exception("on_trade")
            except Exception as e:
                log.warning("feed aggTrade caido (%s)", e)
            self.ws = None
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)


FEED = Feed()


def track(sym: str, ttl: float = None):
    """Empieza a recibir aggTrade de esta moneda (p. ej. 'SOLUSDT')."""
    FEED.want(sym.lower(), ttl or cfg.track_ttl)


def on_trade(d: dict):
    sym = d["s"]
    st = STATES.get(sym)
    if st is None:
        st = STATES[sym] = Sym()
    # 'm' = el comprador es el maker -> la operacion la inicio un VENDEDOR agresivo
    st.add(time.time(), float(d["p"]) * float(d["q"]), not d["m"])


def flow_stats(sym: str, now: float):
    """Medidas de los ultimos 60 s de operaciones agresivas. None si no hay datos."""
    st = STATES.get(sym)
    if not st:
        return None
    tr = [t for t in st.trades if t[0] >= now - WIN]
    if not tr:
        return None
    buy = sum(t[1] for t in tr if t[2])
    sell = sum(t[1] for t in tr if not t[2])
    tot = buy + sell
    if tot <= 0:
        return None
    cover = max(1.0, min(float(WIN), now - st.t0))   # segundos realmente cubiertos
    rate = tot * 60 / cover                          # USD por minuto
    coin = core.COINS.get(sym)
    avg_min = coin.avg_min if coin else 0.0
    q24 = coin.q24 if coin else 0.0
    return {
        "buy": buy, "sell": sell, "tot": tot, "imb": (buy - sell) / tot, "rate": rate,
        "ratio": rate / avg_min if avg_min > 0 else 0.0,
        "n": len(tr), "cover": cover,
        "ready": cover >= cfg.flow_warm and len(tr) >= cfg.flow_trades,
        "big_buy": max((t[1] for t in tr if t[2]), default=0.0),
        "big_sell": max((t[1] for t in tr if not t[2]), default=0.0),
        "whale_thr": max(cfg.whale_min, min(cfg.whale_max, cfg.whale_frac * q24)),
    }


# ---- liquidaciones (todo el mercado de futuros) ----
LIQ: dict = {}


def on_liq(msg: dict):
    o = msg.get("o") or {}
    s = o.get("s")
    if not s or not core.ok_symbol(s):
        return
    px = float(o.get("ap") or o.get("p") or 0)
    qty = float(o.get("z") or o.get("q") or 0)
    now = time.time()
    dq = LIQ.setdefault(s, deque())
    dq.append((now, px * qty, o.get("S", "")))
    while dq and dq[0][0] < now - 60:
        dq.popleft()


def liq_stats(sym: str, now: float):
    """(USD de SHORTS liquidados, USD de LONGS liquidados) en 60 s. Una orden BUY liquida shorts."""
    dq = LIQ.get(sym)
    if not dq:
        return 0.0, 0.0
    sh = sum(u for t, u, s in dq if t >= now - 60 and s == "BUY")
    lg = sum(u for t, u, s in dq if t >= now - 60 and s == "SELL")
    return sh, lg


async def flow_loop():
    await asyncio.gather(
        FEED.run(), FEED.gc(),
        run_ws(f"{cfg.binance_fws}/market/ws/!forceOrder@arr", on_liq),
    )
