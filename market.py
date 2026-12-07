"""Barrido de TODOS los perpetuos USDT de cripto de Binance Futures via !miniTicker@arr (1 msg/s).
Guarda el historico de precio/volumen que usa signals.py y el funding de cada moneda.
Alertas propias (OPCIONALES, apagadas por defecto): sectores calientes y funding extremo.
"""
import asyncio
import logging
import time

import httpx

import core
from config import cfg
from core import COINS, Coin, ago, find, fmt, ok_symbol, run_ws
from notifier import notify
from themes import THEMES

log = logging.getLogger("market")
SYMCOOL: dict = {}
THEME_STATE: dict = {}


def cool_ok(sym, typ, secs):
    now = time.time()
    if now - SYMCOOL.get((sym, typ), 0) < secs:
        return False
    SYMCOOL[(sym, typ)] = now
    return True


def _fl(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def on_tickers(msg):
    if not isinstance(msg, list):
        return
    core.HEALTH["mini"] = time.time()
    for d in msg:
        s = d.get("s", "")
        if not ok_symbol(s):
            continue
        c = COINS.get(s) or COINS.setdefault(s, Coin())
        c.price, c.q24 = float(d["c"]), float(d["q"])
        c.avg_min = c.q24 / 1440


def sweep_once(now: float):
    """Guarda una muestra (ts, precio, vol24h) de cada moneda con liquidez razonable."""
    floor = cfg.min_q24 * 0.5   # histeresis: se guarda un poco por debajo del minimo para no tener huecos
    for c in COINS.values():
        if c.price > 0 and c.q24 >= floor:
            c.hist.append((now, c.price, c.q24))


def theme_check():
    """Sectores calientes (SOLO si THEME_ALERTS=1). Por defecto el sector solo suma puntos a una senal."""
    now = time.time()
    bucket = int(now // 3600)
    for name, bases in THEMES.items():
        hits = []
        for b in bases:
            c = find(b)
            if not c or c.q24 < cfg.min_q24:
                continue
            a = ago(c.hist, now, 3600)
            if a and (c.price / a[1] - 1) * 100 >= cfg.theme_pct:
                hits.append((b, c, c.price / a[1] - 1))
        prev = THEME_STATE.get(name)
        if len(hits) < cfg.theme_min or (prev and prev[0] == bucket and len(hits) <= prev[1]):
            continue
        THEME_STATE[name] = (bucket, len(hits))
        hits.sort(key=lambda x: x[2], reverse=True)
        lines = [f"<b>SECTOR CALIENTE: {name}</b> ({len(hits)}/{len(bases)} monedas +{cfg.theme_pct:g}% en 1h)"]
        for b, c, r in hits:
            lines.append(f"• <b>{b}</b> {r*100:+.1f}% 1h | 24h {fmt(c.q24)}")
        notify("\n".join(lines))


async def sweeper():
    n = 0
    every = max(1, int(30 / max(cfg.sweep_secs, 1)))
    while True:
        await asyncio.sleep(cfg.sweep_secs)
        try:
            sweep_once(time.time())
            n += 1
            if cfg.theme_alerts and n % every == 0:
                theme_check()
        except Exception:
            log.exception("sweep")


async def funding_loop():
    """Funding y prima mark/index de cada moneda (contexto de la senal). Alerta suelta solo si FUNDING_ALERTS=1."""
    async with httpx.AsyncClient(timeout=15) as cl:
        while True:
            try:
                r = await cl.get(cfg.binance_rest_f + "/fapi/v1/premiumIndex")
                if r.status_code != 200:
                    log.warning("premiumIndex HTTP %s", r.status_code)
                else:
                    for d in r.json():
                        s = d.get("symbol", "")
                        c = COINS.get(s)
                        if not c:
                            continue
                        c.fr = _fl(d.get("lastFundingRate")) * 100
                        idx, mk = _fl(d.get("indexPrice")), _fl(d.get("markPrice"))
                        c.prem = (mk / idx - 1) * 100 if idx else 0.0
                        if (cfg.funding_alerts and c.q24 >= cfg.min_q24
                                and (abs(c.fr) >= cfg.funding_pct or abs(c.prem) >= 1.0)
                                and cool_ok(s, "funding", 3600)):
                            crowd = ("longs saturados (riesgo de long squeeze)" if c.fr > 0
                                     else "shorts saturados (riesgo de short squeeze)")
                            notify(f"<b>FUNDING EXTREMO {s}</b>: {c.fr:+.3f}% | prima mark/index "
                                   f"{c.prem:+.2f}%\n{crowd}")
            except Exception as e:
                log.warning("funding fallo: %s", e)
            await asyncio.sleep(60)


async def universe_loop():
    async with httpx.AsyncClient(timeout=20) as cl:
        while True:
            ok = await core.refresh_universe(cl)
            await asyncio.sleep(6 * 3600 if ok else 60)


async def watchdog():
    """Avisa si Binance deja de enviar datos (conexion 'viva' pero muda, ruta equivocada, bloqueo...)."""
    bad = False
    while True:
        await asyncio.sleep(30)
        now = time.time()
        lag_m, lag_a = now - core.HEALTH["mini"], now - core.HEALTH["agg"]
        if (lag_m > 90 or lag_a > 90) and not bad:
            bad = True
            log.error("SIN DATOS de Binance Futures: miniTicker %.0fs, aggTrade %.0fs", lag_m, lag_a)
            notify(f"⚠️ Sin datos de Binance Futures (miniTicker hace {lag_m:.0f}s, aggTrade hace {lag_a:.0f}s). "
                   "Revisa los logs: region bloqueada (HTTP 451) o URL de websocket incorrecta (debe ser /market).")
        elif lag_m <= 90 and lag_a <= 90 and bad:
            bad = False
            notify("✅ Datos de Binance Futures recuperados.")


async def market_loop():
    await asyncio.gather(
        universe_loop(),
        run_ws(f"{cfg.binance_fws}/market/ws/!miniTicker@arr", on_tickers),
        sweeper(), funding_loop(), watchdog(),
    )
