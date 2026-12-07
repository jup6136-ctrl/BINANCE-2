"""Lanzador de compatibilidad: si Railway (o un comando antiguo) sigue apuntando a bot.py,
arranca igualmente el bot nuevo. El programa real esta en main.py."""
import asyncio

from main import main

asyncio.run(main())
