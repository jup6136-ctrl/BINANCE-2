"""Sectores (narrativas) de cripto.

Sirven para dar puntos a una senal cuando varias monedas del mismo sector se mueven a la vez
(signals.py) y para las alertas opcionales de sector (THEME_ALERTS=1).

Cada lista usa el nombre BASE de la moneda en MAYUSCULAS, sin 'USDT' y sin el prefijo 1000 / 1000000
(Binance lista PEPE como 1000PEPEUSDT: aqui se escribe PEPE y el bot lo encuentra solo).
Una moneda puede estar en varios sectores. Las que no existan en Binance Futures se ignoran sin problema.
"""

THEMES = {
    "IA": ["FET", "RENDER", "TAO", "WLD", "ARKM", "VIRTUAL", "AIXBT", "GRASS", "IO", "NEAR",
           "ICP", "AKT", "GRT", "KAITO", "ATH"],
    "MEMES": ["DOGE", "SHIB", "PEPE", "FLOKI", "BONK", "WIF", "POPCAT", "TURBO", "BOME", "NEIRO",
              "PNUT", "MOODENG", "GOAT", "FARTCOIN", "TRUMP", "PENGU", "SPX", "MEW", "DOGS", "PUMP",
              "MUBARAK", "MEME", "ACT", "MOG", "BRETT", "CHEEMS"],
    "L1": ["SOL", "AVAX", "ADA", "DOT", "NEAR", "SUI", "APT", "SEI", "TON", "TRX", "ATOM", "INJ",
           "TIA", "ALGO", "HBAR", "KAS", "S", "BERA", "MON", "ETC", "EGLD", "FLOW"],
    "L2": ["ARB", "OP", "POL", "STRK", "ZK", "MANTA", "METIS", "IMX", "MNT", "ZRO", "BLAST",
           "TAIKO", "SCR"],
    "DEFI": ["UNI", "AAVE", "MKR", "CRV", "LDO", "SNX", "COMP", "SUSHI", "1INCH", "DYDX", "GMX",
             "PENDLE", "ENA", "JUP", "RAY", "CAKE", "MORPHO", "RUNE", "BAL", "FXS", "CVX", "JTO",
             "SKY", "LINK"],
    "LSD-RESTAKING": ["LDO", "ETHFI", "SSV", "RPL", "EIGEN", "REZ", "PENDLE", "ENA", "LISTA"],
    "GAMING": ["AXS", "SAND", "MANA", "GALA", "APE", "BEAM", "PIXEL", "PORTAL", "YGG", "RON", "ENJ",
               "ILV", "MAGIC", "GMT", "XAI", "NOT"],
    "RWA": ["ONDO", "POLYX", "PLUME", "CFG", "OM", "SYRUP", "USUAL"],
    "DEPIN": ["FIL", "AR", "HNT", "IOTX", "THETA", "ANKR", "RENDER", "GRASS", "IO", "AKT", "ATH",
              "STORJ"],
    "PRIVACIDAD": ["ZEC", "DASH", "XMR", "ROSE", "ZEN", "SCRT"],
    "BTCFI": ["ORDI", "SATS", "STX", "BABY", "MERL", "RATS", "BB", "CORE"],
    "PERP-DEX": ["HYPE", "ASTER", "AVNT", "DYDX", "GMX", "APEX", "JUP", "DRIFT"],
    "PAGOS": ["XRP", "XLM", "HBAR", "ALGO", "LTC", "BCH", "QNT"],
}
