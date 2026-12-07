import asyncio
import logging
import sys

from config import cfg
from flow import flow_loop
from market import market_loop
from notifier import send
from signals import signals_loop

# stdout (no stderr): Railway pinta en ROJO todo lo que sale por stderr, aunque sea INFO.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # emojis en logs sin romper nada
except Exception:
    pass
logging.basicConfig(stream=sys.stdout, level=logging.INFO,
                    format="%(asctime)s %(name)s %(levelname)s %(message)s")
# httpx loguea la URL completa de cada peticion; la de Telegram lleva el TOKEN dentro.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

log = logging.getLogger("main")


async def main():
    if not cfg.token or not cfg.chat_id:
        log.error("FALTAN variables TELEGRAM_BOT_TOKEN y/o TELEGRAM_CHAT_ID en Railway "
                  "-> modo DRY-RUN: las alertas SOLO se escriben en el log, NO llegan a Telegram. "
                  "(token definido=%s, chat_id definido=%s)", bool(cfg.token), bool(cfg.chat_id))
    else:
        log.info("Telegram configurado (chat_id=%s)", cfg.chat_id)
    log.info("config: min_q24=%.0f move_5m=%.2f z_min=%.1f rvol_5m=%.1f min_score=%d max/h=%d",
             cfg.min_q24, cfg.move_5m, cfg.z_min, cfg.rvol_5m, cfg.min_score, cfg.max_signals_hour)
    await send("<b>Bot cripto activo - SOLO FUTUROS, entradas a 5 min</b>\n"
               "Perpetuos USDT de cripto en Binance Futures (sin spot, sin acciones/indices tokenizados).\n"
               f"Solo avisa cuando coinciden impulso 5m + volumen + flujo + contexto (score >= {cfg.min_score}, "
               f"max {cfg.max_signals_hour}/h, liquidez >= ${cfg.min_q24/1e6:.0f}M/24h).\n"
               "Calentamiento ~25 min antes de la primera senal. Entrada/stop/objetivos son niveles de "
               "referencia por volatilidad, no asesoramiento financiero.")
    await asyncio.gather(market_loop(), flow_loop(), signals_loop())


if __name__ == "__main__":
    asyncio.run(main())
