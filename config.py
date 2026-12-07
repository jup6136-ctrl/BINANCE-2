"""Configuracion por variables de entorno (Railway -> Variables). Todo tiene valor por defecto.

OJO: si en Railway ya tienes variables con estos nombres (MIN_Q24, MOVE_5M, RVOL_5M, FLOW_RATIO,
FLOW_IMBALANCE, FLOW_MIN, TRACK_TTL...) sobreescriben los defaults de aqui. Borralas o actualizalas.
"""
import os
from dataclasses import dataclass, field


def _f(n, d):
    return float(os.getenv(n, d))


def _i(n, d):
    return int(float(os.getenv(n, d)))


def _b(n, d="0"):
    return os.getenv(n, d).strip().lower() in ("1", "true", "yes", "on", "si")


def _s(n, d=""):
    """Lee una variable de entorno y la limpia (espacios, comillas, saltos de linea)."""
    return os.getenv(n, d).strip().strip("\"'").strip()


def _l(n, d=""):
    return [x.strip().upper() for x in os.getenv(n, d).split(",") if x.strip()]


@dataclass
class Config:
    token: str = _s("TELEGRAM_BOT_TOKEN").removeprefix("bot")
    chat_id: str = _s("TELEGRAM_CHAT_ID")

    # --- Binance USDS-M Futures (SOLO futuros) ---
    # Desde 2026-04-23 las rutas antiguas (/ws, /stream) ya no entregan miniTicker/aggTrade/forceOrder:
    # hay que usar /market. El codigo anade la ruta; aqui solo va el dominio.
    binance_fws: str = _s("BINANCE_FWS", "wss://fstream.binance.com").rstrip("/")
    binance_rest_f: str = _s("BINANCE_REST_F", "https://fapi.binance.com").rstrip("/")

    # --- universo ---
    min_q24: float = _f("MIN_Q24", "30000000")   # volumen 24h minimo (USDT): monedas finas = ruido
    blacklist: list = field(default_factory=lambda: _l("BLACKLIST"))   # bases extra a ignorar
    pinned: list = field(default_factory=lambda: [
        s.strip().lower() for s in os.getenv("PINNED", "btcusdt,ethusdt").split(",") if s.strip()])
    sweep_secs: int = _i("SWEEP_SECS", "5")      # cada cuanto se guarda precio/volumen de cada moneda
    eval_secs: int = _i("EVAL_SECS", "3")        # cada cuanto el motor revisa candidatas

    # --- 1) impulso en 5 min (puertas duras) ---
    move_5m: float = _f("MOVE_5M", "0.6")        # % minimo de movimiento en 5 min
    z_min: float = _f("Z_MIN", "2.0")            # y >= Z_MIN veces el rango tipico de 5 min de ESA moneda
    rvol_5m: float = _f("RVOL_5M", "2.5")        # volumen 5 min vs normal (estimado con el vol. 24h)
    max_ext: float = _f("MAX_EXT", "4.0")        # % : si ya se movio mas, es perseguir -> se descarta

    # --- 2) flujo de operaciones (aggTrade, ventana 60 s) ---
    flow_imbalance: float = _f("FLOW_IMBALANCE", "0.30")   # desbalance agresivo compra/venta a favor
    flow_ratio: float = _f("FLOW_RATIO", "2.0")            # volumen 60s vs normal por minuto
    flow_min: float = _f("FLOW_MIN", "50000")              # USD/min minimos en el flujo
    flow_warm: int = _i("FLOW_WARM", "20")                 # s de datos antes de fiarse del flujo
    flow_trades: int = _i("FLOW_TRADES", "8")              # operaciones minimas en la ventana

    # --- 3) contexto (suma/resta puntos o bloquea) ---
    btc_block: float = _f("BTC_BLOCK", "0.35")   # % : alt contra un BTC moviendose asi en 5m -> bloqueo
    whale_min: float = _f("WHALE_MIN", "30000")
    whale_max: float = _f("WHALE_MAX", "1000000")
    whale_frac: float = 0.0003                   # ballena = 0.03% del vol. 24h, entre min y max
    liq_usd: float = _f("LIQ_USD", "150000")     # liquidaciones a favor (60 s) que suman puntos
    funding_pct: float = _f("FUNDING_PCT", "0.1")

    # --- 4) seleccion final ---
    min_score: int = _i("MIN_SCORE", "65")       # 0-100. 60 equilibrado | 65 selectivo | 75 muy selectivo
    confirm_secs: int = _i("CONFIRM_SECS", "6")  # el setup debe mantenerse N s antes de avisar
    watch_secs: int = _i("WATCH_SECS", "150")    # tiempo maximo para que el flujo confirme
    pre_cool: int = _i("PRE_COOL", "300")        # no reabrir vigilancia de una moneda descartada
    max_watch: int = _i("MAX_WATCH", "20")       # monedas vigiladas a la vez
    sig_cool: int = _i("SIG_COOL", "1200")       # s entre senales de la MISMA moneda
    max_signals_hour: int = _i("MAX_SIGNALS_HOUR", "6")

    # --- niveles de referencia (por volatilidad de 5m, NO son consejo financiero) ---
    stop_atr: float = _f("STOP_ATR", "1.2")      # stop = STOP_ATR x rango tipico 5m ...
    stop_min: float = _f("STOP_MIN", "0.4")      # ... acotado entre STOP_MIN % ...
    stop_max: float = _f("STOP_MAX", "2.0")      # ... y STOP_MAX %
    tp1_r: float = _f("TP1_R", "1.0")            # objetivos en multiplos del riesgo
    tp2_r: float = _f("TP2_R", "2.0")
    track_secs: int = _i("TRACK_SECS", "900")    # seguimiento del resultado de cada senal (log)
    send_results: bool = _b("SEND_RESULTS", "0") # 1 = tambien mandar el resultado a Telegram

    # --- alertas sueltas de antes (APAGADAS por defecto: no sirven para entradas a 5 min) ---
    theme_alerts: bool = _b("THEME_ALERTS", "0")
    theme_pct: float = _f("THEME_PCT", "3")
    theme_min: int = _i("THEME_MIN", "3")
    funding_alerts: bool = _b("FUNDING_ALERTS", "0")

    track_ttl: int = _i("TRACK_TTL", "300")
    max_alerts_min: int = _i("MAX_ALERTS_MIN", "20")   # freno anti-spam global


cfg = Config()
