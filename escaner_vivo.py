"""Escáner de Ideas y Momentum en Vivo (Horario oficial de Nueva York - ET)."""
import asyncio
import os
import threading
import time as pytime
import urllib.parse
import urllib.request
from collections import defaultdict, deque
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from alpaca.data.enums import Adjustment, DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.live import StockDataStream
from alpaca.data.requests import StockBarsRequest, StockSnapshotRequest
from alpaca.data.timeframe import TimeFrame
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import AssetClass, AssetStatus
from alpaca.trading.requests import GetAssetsRequest, GetCalendarRequest

# ---------- Configuración Principal ----------
NIVELES = (500, 400, 300)     # % de ganancia (300%, 400%, 500% o más)
SESIONES = 252                # 252 sesiones = 1 año bursátil
PRECIO_MIN = 1.0              # Precio mínimo en USD
VOLUMEN_MIN = 9_000_000       # Volumen mínimo de 9 millones
VENTANA = 180                 # Ventana: menos de 3 minutos (180 s)
VIGILAR = 30                  # Límite máximo simultáneo en plan gratis

FEED = DataFeed.IEX           # Cambiar a DataFeed.SIP si tienes suscripción SIP
MAXIMOS = 60 if FEED == DataFeed.SIP else 12
COOLDOWN_SEGUNDOS = 300       # Pausa de 5 min entre alertas de la misma acción

KEY = os.environ["APCA_API_KEY_ID"]
SECRET = os.environ["APCA_API_SECRET_KEY"]
TG_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
TG_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

NY = ZoneInfo("America/New_York")
data = StockHistoricalDataClient(KEY, SECRET)
trading = TradingClient(KEY, SECRET, paper=True)


def trocear(mensaje, limite=4000):
    trozo = ""
    for linea in mensaje.split("\n"):
        if trozo and len(trozo) + len(linea) + 1 > limite:
            yield trozo
            trozo = linea
        else:
            trozo = f"{trozo}\n{linea}" if trozo else linea
    if trozo:
        yield trozo


def enviar_telegram(mensaje: str) -> None:
    print(mensaje)
    if not TG_TOKEN or not TG_CHAT_ID:
        return
    for trozo in trocear(mensaje):
        try:
            url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
            payload = urllib.parse.urlencode({
                "chat_id": TG_CHAT_ID,
                "text": trozo,
                "parse_mode": "HTML",
                "disable_web_page_preview": "true",
            }).encode("utf-8")
            req = urllib.request.Request(url, data=payload, method="POST")
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp.read()
        except Exception as e:
            print(f"[Error Telegram] {e}")


def verificar_calendario_ny():
    hoy_ny = datetime.now(NY).date()
    calendario = trading.get_calendar(GetCalendarRequest(start=hoy_ny, end=hoy_ny))
    if not calendario or calendario[0].date != hoy_ny:
        return None, None
    sesion = calendario[0]
    return sesion.open.time(), sesion.close.time()


def esperar_hasta_ny(hora_objetivo: time):
    while True:
        ahora_ny = datetime.now(NY)
        objetivo_dt = datetime.combine(ahora_ny.date(), hora_objetivo, tzinfo=NY)
        faltan = (objetivo_dt - ahora_ny).total_seconds()
        if faltan <= 0:
            break
        print(f"Hora actual NY: {ahora_ny:%H:%M:%S} ET | Esperando {hora_objetivo:%H:%M} ET ({int(faltan // 60)} min)...")
        pytime.sleep(min(faltan, 60))


def lotes(lista, n=200):
    for i in range(0, len(lista), n):
        yield lista[i:i + n]


def buscar_ganadoras():
    activos = trading.get_all_assets(GetAssetsRequest(
        status=AssetStatus.ACTIVE, asset_class=AssetClass.US_EQUITY))
    simbolos = [
        a.symbol for a in activos
        if a.tradable and a.exchange.value != "OTC" and a.symbol.isalpha()
    ]
    ahora = datetime.now(timezone.utc)
    fin = datetime.combine(datetime.now(NY).date(), time(0), tzinfo=NY)
    filas = []
    print(f"Escaneando {len(simbolos)} acciones (Volumen >= {VOLUMEN_MIN:,})...")

    for grupo in lotes(simbolos):
        barras = data.get_stock_bars(StockBarsRequest(
            symbol_or_symbols=grupo,
            timeframe=TimeFrame.Day,
            start=ahora - timedelta(days=int(SESIONES * 1.6) + 15),
            end=fin,
            adjustment=Adjustment.ALL,
            feed=DataFeed.SIP,
        )).data
        for s, b in barras.items():
            if len(b) < 2:
                continue
            cierre = b[-1].close
            vol = b[-1].volume
            if cierre < PRECIO_MIN or vol < VOLUMEN_MIN:
                continue
            dia = (cierre / b[-2].close - 1) * 100
            largo = ((cierre / b[-SESIONES - 1].close - 1) * 100
                     if len(b) > SESIONES else None)
            filas.append((s, cierre, dia, largo, vol))
    return filas


def informe(filas, hora_cierre: time):
    con_periodo = sorted(
        (f for f in filas if f[3] is not None and f[3] >= min(NIVELES)),
        key=lambda f: f[3],
        reverse=True,
    )

    lineas = [
        "📊 <b>RADAR DE LÍDERES (+300% / +400% / +500%)</b>",
        f"Filtro: Vol última sesión ≥ <b>{VOLUMEN_MIN / 1e6:.0f}M</b> | Cierre NY: <b>{hora_cierre:%H:%M} ET</b>\n",
    ]

    anterior = float("inf")
    for nivel in NIVELES:
        grupo_nivel = [f for f in con_periodo if nivel <= f[3] < anterior]
        lineas.append(f"🔥 <b>Ganancia ≥ {nivel}%:</b>")
        if grupo_nivel:
            for s, precio, dia, g, vol in grupo_nivel:
                lineas.append(
                    f"• <b>{s}</b>: ${precio:.2f} | <b>+{g:,.0f}%</b> "
                    f"(Sesión previa: {dia:+.1f}%, Vol: {vol / 1e6:.1f}M)"
                )
        else:
            lineas.append("• <i>Sin candidatos hoy</i>")
        lineas.append("")
        anterior = nivel

    del_dia = sorted(filas, key=lambda f: f[2], reverse=True)
    lista = [f[0] for f in con_periodo][:VIGILAR // 2]
    for f in del_dia:
        if len(lista) >= VIGILAR:
            break
        if f[0] not in lista:
            lista.append(f[0])

    if lista:
        lineas.append(
            f"🎯 <b>Vigilancia en vivo ({len(lista)} acciones)</b>\n"
            f"• Feed: <b>{FEED.value.upper()}</b> | Gatillo: <b>{MAXIMOS} máximos en &lt; {VENTANA // 60} min</b>\n"
            f"• Lista: {', '.join(lista)}"
        )
    else:
        lineas.append("⚠️ Ninguna acción cumplió el volumen de 9M.")

    enviar_telegram("\n".join(lineas))
    return lista


def vigilar(simbolos, hora_apertura: time, hora_cierre: time):
    maximo = {}
    cierre_previo = {}
    marcas = defaultdict(deque)
    ultima_alerta = {}
    hoy = datetime.now(NY).date()

    snaps = data.get_stock_snapshot(StockSnapshotRequest(
        symbol_or_symbols=simbolos, feed=FEED))
    for s, snap in snaps.items():
        d, p = snap.daily_bar, snap.previous_daily_bar
        es_de_hoy = bool(d) and d.timestamp.astimezone(NY).date() == hoy
        ref = p if es_de_hoy else d
        if ref:
            cierre_previo[s] = ref.close
        if es_de_hoy and datetime.now(NY).time() >= hora_apertura:
            maximo[s] = d.high

    stream = StockDataStream(KEY, SECRET, feed=FEED)

    async def al_operar(t):
        momento = t.timestamp.astimezone(NY)
        if momento.date() != hoy or momento.time() < hora_apertura:
            return
        if momento.time() >= hora_cierre:
            return
        if set(t.conditions or []) & {"I", "W", "Z", "U", "4", "7", "P"}:
            return

        s = t.symbol
        if s not in maximo:
            maximo[s] = t.price
            return
        if t.price <= maximo[s]:
            return

        maximo[s] = t.price
        q = marcas[s]
        q.append(t.timestamp)
        while (t.timestamp - q[0]).total_seconds() >= VENTANA:
            q.popleft()

        if len(q) < MAXIMOS:
            return
        prev = ultima_alerta.get(s)
        if prev and (t.timestamp - prev).total_seconds() < COOLDOWN_SEGUNDOS:
            return

        n = len(q)
        seg = (q[-1] - q[0]).total_seconds()
        cambio_dia = (
            f" ({(t.price / cierre_previo[s] - 1) * 100:+.1f}% hoy)"
            if s in cierre_previo else ""
        )
        ultima_alerta[s] = t.timestamp
        q.clear()

        asyncio.get_running_loop().run_in_executor(None, enviar_telegram, (
            f"🚨 <b>IDEA DE COMERCIO: ${s}</b>\n"
            f"• Ruptura: <b>{n} nuevos máximos</b> en <b>{seg:.0f}s</b> (&lt; 3 min)\n"
            f"• Precio: <b>${t.price:.2f}</b>{cambio_dia}\n"
            f"• Hora NY: {momento:%H:%M:%S} ET | "
            f"<a href='https://www.tradingview.com/chart/?symbol={s}'>Ver Gráfico</a>"
        ))

    def cerrar():
        enviar_telegram(f"🏁 <b>Escáner en vivo cerrado:</b> Fin de sesión NY ({hora_cierre:%H:%M} ET).")
        stream.stop()

    faltan = (datetime.combine(hoy, hora_cierre, tzinfo=NY) - datetime.now(NY)).total_seconds()
    reloj = threading.Timer(max(1, faltan), cerrar)
    reloj.daemon = True

    stream.subscribe_trades(al_operar, *simbolos)
    print(f"\nVigilando en vivo ({FEED.value.upper()}): {', '.join(simbolos)}")
    reloj.start()
    stream.run()


if __name__ == "__main__":
    hora_apertura, hora_cierre = verificar_calendario_ny()

    if not hora_apertura:
        enviar_telegram("📅 <b>Bolsa cerrada hoy:</b> Fin de semana o festivo en NYSE/NASDAQ.")
    elif datetime.now(NY).time() >= hora_cierre:
        print(f"Sesión NY ya finalizada ({hora_cierre:%H:%M} ET). Saliendo sin ejecutar.")
    else:
        esperar_hasta_ny(time(9, 25))
        lista = informe(buscar_ganadoras(), hora_cierre)
        if lista:
            vigilar(lista, hora_apertura, hora_cierre)
