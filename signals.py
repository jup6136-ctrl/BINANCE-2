"""Motor de senales: ENTRADAS A 5 MINUTOS en futuros perpetuos USDT de cripto.

Una moneda solo genera alerta si coinciden VARIAS cosas a la vez y en la misma direccion:
  1) impulso en 5 min medido contra la volatilidad de ESA moneda (no un % fijo para todas)
  2) volumen 5 min anomalo
  3) flujo agresivo de operaciones (aggTrade) a favor, con volumen real
  4) ruptura del rango de los ~30 min previos (suma puntos)
  5) contexto: BTC no en contra, sector, liquidaciones, tendencia 1h, funding (suman/restan)
Flujo:  scan() abre vigilancia -> judge() re-evalua con todo -> fire() avisa UNA vez -> follow() mide el resultado.
"""
import asyncio
import logging
import statistics
import time
from collections import deque

import flow
from config import cfg
from core import COINS, ago, clamp, find, fmt, fp
from notifier import notify
from themes import THEMES

log = logging.getLogger("signals")

PRE = 0.7            # la vigilancia se abre al 70% de los umbrales de impulso/volumen
WATCH: dict = {}     # sym -> {"d", "t0", "last", "ok_since", "why"}
PRE_COOL: dict = {}  # sym -> hasta cuando no reabrir vigilancia
SIG_LAST: dict = {}  # sym -> ts de la ultima senal
SIG_TIMES: deque = deque()   # ts de senales emitidas (tope por hora)
OPEN: list = []      # senales en seguimiento
STATS = {"n": 0, "TP2": 0, "TP1": 0, "STOP": 0, "TIME": 0}
_bad: set = set()    # (donde, simbolo) ya registrados: un fallo en UNA moneda no debe tumbar el motor entero


def _oops(where, sym):
    if (where, sym) not in _bad:
        _bad.add((where, sym))
        log.exception("fallo en %s con %s (se aisla y se sigue con el resto)", where, sym)


# ----------------------------------------------------------------------------- medidas
def quick(c, now):
    """(ret 1m, ret 5m, volumen 5m vs normal). El volumen se estima con el cambio del vol. 24h."""
    a60, a300 = ago(c.hist, now, 60), ago(c.hist, now, 300)
    if not a60 or not a300 or c.avg_min <= 0 or a60[1] <= 0 or a300[1] <= 0:
        return None
    e5 = c.avg_min * (now - a300[0]) / 60
    rv5 = max(c.q24 - a300[2] + e5, 0) / e5
    return c.price / a60[1] - 1, c.price / a300[1] - 1, rv5


def typ_range(hist, now, win=300, n=10, min_n=4):
    """Rango tipico (max/min-1, mediana) de las ultimas n ventanas de 5 min ANTERIORES a la actual."""
    bk = {}
    for ts, p, _ in reversed(hist):
        k = int((now - ts) // win)
        if k < 1:
            continue
        if k > n:
            break
        b = bk.get(k)
        if b is None:
            bk[k] = [p, p, 1]
        else:
            if p < b[0]:
                b[0] = p
            if p > b[1]:
                b[1] = p
            b[2] += 1
    rngs = [hi / lo - 1 for lo, hi, cnt in bk.values() if cnt >= 3 and lo > 0]
    return statistics.median(rngs) if len(rngs) >= min_n else None


def levels(hist, now, near=300, far=2100, min_span=900):
    """(maximo, minimo, segundos cubiertos) de los ~30 min ANTERIORES al impulso (sin los ultimos 5 min)."""
    hi = lo = oldest = None
    for ts, p, _ in reversed(hist):
        age = now - ts
        if age < near:
            continue
        if age > far:
            break
        if hi is None or p > hi:
            hi = p
        if lo is None or p < lo:
            lo = p
        oldest = age
    if hi is None or oldest - near < min_span:
        return None
    return hi, lo, oldest - near


def move_floor(rng):
    """% minimo de impulso en 5m: MOVE_5M, pero baja hasta 0.3% en monedas muy poco volatiles (BTC/ETH),
    donde 0.6% en 5 min casi nunca ocurre."""
    return max(0.3, min(cfg.move_5m, 3 * rng * 100))


def btc_r5(now):
    b = COINS.get("BTCUSDT")
    a = ago(b.hist, now, 300) if b else None
    return b.price / a[1] - 1 if a and b.price > 0 else 0.0


def sector_peers(sym, d, now):
    """Cuantas monedas del mismo sector subieron/bajaron >=1% en 15 min en la misma direccion."""
    base = sym[:-4]
    for pre in ("1000000", "1000"):
        if base.startswith(pre):
            base = base[len(pre):]
            break
    best, name = 0, ""
    for th, bases in THEMES.items():
        if base not in bases:
            continue
        n = 0
        for b in bases:
            c = find(b) if b != base else None
            if not c or c.q24 < cfg.min_q24:
                continue
            a = ago(c.hist, now, 900)
            if a and (c.price / a[1] - 1) * d >= 0.01:
                n += 1
        if n > best:
            best, name = n, th
    return best, name


# ----------------------------------------------------------------------------- evaluacion
def assess(sym, c, d, now):
    """Evalua el setup en la direccion d (+1 long / -1 short).
    Devuelve dict: no = motivo de bloqueo (None si pasa todas las puertas), wait = bloqueo transitorio,
    score 0-100, ok/info = lineas para el mensaje, rng = rango tipico 5m (para el stop)."""
    R = {"d": d, "no": None, "wait": False, "score": 0, "rng": 0.0, "ok": [], "info": []}
    q = quick(c, now)
    rng = typ_range(c.hist, now)
    if q is None or rng is None:
        R["no"], R["wait"] = "calentando historico", True
        return R
    r1, r5, rv5 = q
    R["rng"] = rng
    mv = r5 * d * 100                              # % de impulso a favor
    z = r5 * d / max(rng, 0.0008)                  # impulso en multiplos del rango tipico de 5m
    btc = btc_r5(now) if sym != "BTCUSDT" else 0.0

    # ---- puertas duras (si falla una, no hay senal) ----
    floor = move_floor(rng)
    if mv < floor or z < cfg.z_min:
        R["no"] = f"impulso insuficiente ({mv:+.2f}% < {floor:.2f}% o {z:.1f}x < {cfg.z_min:g}x su rango)"
    elif mv > cfg.max_ext:
        R["no"] = f"impulso ya extendido ({mv:.1f}%): seria perseguir"
    elif r1 * d < -0.1 * r5 * d:
        R["no"] = "el ultimo minuto ya retrocede"
    elif rv5 < cfg.rvol_5m:
        R["no"] = f"volumen bajo ({rv5:.1f}x)"
    elif btc * d <= -cfg.btc_block / 100 and z < 4:
        R["no"] = f"BTC en contra ({btc*100:+.2f}% 5m)"
    if R["no"]:
        return R

    fl = flow.flow_stats(sym, now)
    if not fl or not fl["ready"]:
        R["no"], R["wait"] = "esperando flujo de operaciones", True
        return R
    imb = fl["imb"] * d
    if imb < cfg.flow_imbalance or fl["ratio"] < cfg.flow_ratio or fl["rate"] < cfg.flow_min:
        R["no"] = f"flujo no confirma (desbalance {imb*100:+.0f}%, {fl['ratio']:.1f}x)"
        return R

    # ---- puntos ----
    pts = 10 + 15 * clamp((z - cfg.z_min) / 1.5)
    R["ok"].append(f"Impulso 5m {r5*100:+.2f}% ({z:.1f}x su rango normal)")
    pts += 8 + 12 * clamp((rv5 - cfg.rvol_5m) / (1.5 * cfg.rvol_5m))
    R["ok"].append(f"Volumen {rv5:.1f}x en 5m (est.) | {fl['ratio']:.1f}x en {fl['cover']:.0f}s")
    pts += 10 + 15 * clamp((imb - cfg.flow_imbalance) / 0.4)
    R["ok"].append(f"Flujo {'comprador' if d > 0 else 'vendedor'} {imb*100:.0f}%: "
                   f"compra {fmt(fl['buy'])} / venta {fmt(fl['sell'])}")

    lv = levels(c.hist, now)
    if lv:
        lvl = lv[0] if d > 0 else lv[1]
        if (c.price - lvl) * d > 0:
            pts += 15
            R["ok"].append(f"Rompe el {'maximo' if d > 0 else 'minimo'} de {lv[2]/60:.0f}m ({fp(lvl)})")
        else:
            R["info"].append("sin ruptura del rango previo")

    if sym != "BTCUSDT":
        if btc * d >= 0.0015:
            pts += 5
            R["ok"].append(f"BTC a favor ({btc*100:+.2f}% 5m)")
        elif btc * d <= -0.0015:
            pts -= 5
            R["info"].append(f"BTC en contra ({btc*100:+.2f}% 5m)")

    a5, a1h = ago(c.hist, now, 300), ago(c.hist, now, 3600)
    if a5 and a1h:
        pre = (a5[1] / a1h[1] - 1) * d             # tendencia de la hora ANTERIOR al impulso
        if pre >= 0.003:
            pts += 3
            R["ok"].append("A favor de la tendencia de 1h")
        elif pre <= -0.01:
            pts -= 5
            R["info"].append("contra la tendencia de 1h")

    n, th = sector_peers(sym, d, now)
    if n >= 2:
        pts += 4
        R["ok"].append(f"Sector {th}: {n} monedas mas en la misma direccion (15m)")

    ls, ll = flow.liq_stats(sym, now)
    lq = ls if d > 0 else ll
    if lq >= cfg.liq_usd:
        pts += 5
        R["ok"].append(f"Liquidaciones de {'shorts' if d > 0 else 'longs'} {fmt(lq)} (60s)")

    big = fl["big_buy"] if d > 0 else fl["big_sell"]
    if big >= fl["whale_thr"]:
        pts += 3
        R["ok"].append(f"Operacion grande a favor {fmt(big)}")

    if c.fr * d >= cfg.funding_pct / 2:
        pts -= 5
        R["info"].append(f"funding saturado en tu lado ({c.fr:+.3f}%)")

    R["score"] = int(round(clamp(pts, 0, 100)))
    return R


# ----------------------------------------------------------------------------- motor
def scan(now):
    """Mira todas las monedas liquidas; las que ya muestran impulso+volumen pasan a vigilancia."""
    cands = []
    for sym, c in list(COINS.items()):
        try:
            if c.price <= 0 or c.q24 < cfg.min_q24 or c.avg_min <= 0:
                continue
            q = quick(c, now)
            if q is None:
                continue
            r1, r5, rv5 = q
            if abs(r5) * 100 < 0.3 * PRE or rv5 < cfg.rvol_5m * PRE:      # filtro barato primero
                continue
            rng = typ_range(c.hist, now)
            if rng is None or abs(r5) * 100 < move_floor(rng) * PRE or abs(r5) / max(rng, 0.0008) < cfg.z_min * PRE:
                continue
            d = 1 if r5 > 0 else -1
            w = WATCH.get(sym)
            if w:
                if w["d"] == d:
                    w["last"] = now
                continue
            if now < PRE_COOL.get(sym, 0) or now - SIG_LAST.get(sym, 0) < cfg.sig_cool:
                continue
            cands.append((abs(r5) * rv5, sym, d))
        except Exception:
            _oops("scan", sym)
    cands.sort(reverse=True)
    for _, sym, d in cands:
        if len(WATCH) >= cfg.max_watch:
            break
        WATCH[sym] = {"d": d, "t0": now, "last": now, "ok_since": None, "why": ""}
        flow.track(sym, cfg.watch_secs + 60)
        log.info("vigilando %s %s", sym, "LONG" if d > 0 else "SHORT")


def judge(now):
    ready = []
    for sym, w in list(WATCH.items()):
        c = COINS.get(sym)
        side = "LONG" if w["d"] > 0 else "SHORT"
        if c is None or now - w["t0"] > cfg.watch_secs or now - w["last"] > 20:
            WATCH.pop(sym, None)
            PRE_COOL[sym] = now + cfg.pre_cool
            log.info("descartada %s %s: %s", sym, side, w["why"] or "el impulso se apago")
            continue
        try:
            a = assess(sym, c, w["d"], now)
        except Exception:
            _oops("judge", sym)
            WATCH.pop(sym, None)
            PRE_COOL[sym] = now + cfg.pre_cool
            continue
        w["why"] = a["no"] or f"score {a['score']} < {cfg.min_score}"
        if a["no"] is None and a["score"] >= cfg.min_score:
            w["ok_since"] = w["ok_since"] or now
            if now - w["ok_since"] >= cfg.confirm_secs:
                ready.append((a["score"], sym, c, a))
        else:
            w["ok_since"] = None
    for _, sym, c, a in sorted(ready, key=lambda x: -x[0]):
        WATCH.pop(sym, None)
        fire(sym, c, a, now)


def render(sym, c, a, entry, stop, tp1, tp2, risk):
    d = a["d"]
    lines = [f"{'🟢' if d > 0 else '🔴'} <b>{'LONG' if d > 0 else 'SHORT'} {sym}</b> | entrada 5m | "
             f"score {a['score']}/100",
             f"Entrada ref <b>{fp(entry)}</b> | Stop ref {fp(stop)} (riesgo {risk*100:.2f}%) | "
             f"Obj {fp(tp1)} ({cfg.tp1_r:g}R) / {fp(tp2)} ({cfg.tp2_r:g}R)"]
    lines += [f"✓ {t}" for t in a["ok"]]
    lines += [f"· {t}" for t in a["info"]]
    lines.append(f"24h {fmt(c.q24)} | funding {c.fr:+.3f}%")
    return "\n".join(lines)


def fire(sym, c, a, now):
    d = a["d"]
    side = "LONG" if d > 0 else "SHORT"
    while SIG_TIMES and SIG_TIMES[0] < now - 3600:
        SIG_TIMES.popleft()
    if len(SIG_TIMES) >= cfg.max_signals_hour:
        PRE_COOL[sym] = now + cfg.pre_cool
        log.info("%s %s score %d descartada: tope de %d senales/hora", sym, side, a["score"], cfg.max_signals_hour)
        return
    px = c.price
    risk = min(max(cfg.stop_atr * a["rng"], cfg.stop_min / 100), cfg.stop_max / 100)
    stop = px * (1 - d * risk)
    tp1 = px * (1 + d * risk * cfg.tp1_r)
    tp2 = px * (1 + d * risk * cfg.tp2_r)
    notify(render(sym, c, a, px, stop, tp1, tp2, risk))
    SIG_TIMES.append(now)
    SIG_LAST[sym] = now
    OPEN.append({"sym": sym, "d": d, "score": a["score"], "entry": px, "risk": risk, "t0": now,
                 "mfe": 0.0, "mae": 0.0, "tp1": False})
    log.info("SENAL %s %s score=%d entrada=%s stop=%s", sym, side, a["score"], fp(px), fp(stop))


def follow(now):
    """Sigue cada senal hasta stop / objetivo 2 / TRACK_SECS y deja el resultado en el log
    (sin comisiones ni slippage). Sirve para calibrar MIN_SCORE con datos reales."""
    for o in list(OPEN):
        c = COINS.get(o["sym"])
        if not c or c.price <= 0 or o["entry"] <= 0 or o["risk"] <= 0:
            continue
        r = (c.price / o["entry"] - 1) * o["d"] / o["risk"]      # resultado en multiplos de R
        o["mfe"], o["mae"] = max(o["mfe"], r), min(o["mae"], r)
        if r >= cfg.tp1_r:
            o["tp1"] = True
        end = None
        if r <= -1:
            end = "STOP"
        elif r >= cfg.tp2_r:
            end = "TP2"
        elif now - o["t0"] >= cfg.track_secs:
            end = "TP1" if o["tp1"] else "TIME"
        if not end:
            continue
        OPEN.remove(o)
        STATS["n"] += 1
        STATS[end] += 1
        side = "LONG" if o["d"] > 0 else "SHORT"
        log.info("RESULTADO %s %s score=%d -> %s | ahora %+.2fR | max %+.2fR min %+.2fR | %.1f min | "
                 "acumulado n=%d TP2=%d TP1=%d STOP=%d TIME=%d", o["sym"], side, o["score"], end, r,
                 o["mfe"], o["mae"], (now - o["t0"]) / 60, STATS["n"], STATS["TP2"], STATS["TP1"],
                 STATS["STOP"], STATS["TIME"])
        if cfg.send_results:
            notify(f"Resultado {o['sym']} {side}: {end} ({r:+.2f}R, max {o['mfe']:+.2f}R)")


async def signals_loop():
    while True:
        await asyncio.sleep(cfg.eval_secs)
        now = time.time()
        try:
            scan(now)
            judge(now)
            follow(now)
        except Exception:
            log.exception("signals")
