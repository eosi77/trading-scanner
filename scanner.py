import os
import datetime
import pytz
import requests
import yfinance as yf
import pandas as pd
import numpy as np

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

WATCHLIST = [
    "AAPL", "MSFT", "NVDA", "AMD", "TSLA", "META", "AMZN", "GOOGL", "NFLX",
    "PLTR", "SOFI", "NIO", "LCID", "UBER", "DKNG", "MARA", "RIOT", "COIN",
    "HOOD", "XYZ", "PYPL", "INTC", "CCL", "AAL", "DAL", "F", "BAC", "PFE",
    "SNAP", "ROKU", "RKLB", "SMCI", "ARM", "MU", "QCOM"
]

BLOQUE_USD = 333.0
RIESGO_MAX_USD = 10.0

# Feriados principales de NYSE/NASDAQ (MM-DD)
FERIADOS_NYSE = {
    "01-01", "01-19", "01-20", "02-16", "02-17", "04-03", "05-25",
    "06-19", "07-03", "07-04", "09-07", "11-26", "12-25"
}

def enviar_telegram(mensaje):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("Faltan credenciales:", mensaje)
        return
    base = "https://" + "api.telegram.org/bot"
    url = base + TELEGRAM_TOKEN + "/sendMessage"
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": mensaje}
    resp = requests.post(url, json=payload)
    print("Respuesta Telegram:", resp.status_code)

def calcular_atr_y_liquidez(df_diario):
    if len(df_diario) < 21:
        return None
    vol_promedio = df_diario["Volume"].iloc[-21:-1].mean()
    if vol_promedio < 2_000_000:
        return None

    high = df_diario["High"]
    low = df_diario["Low"]
    close_prev = df_diario["Close"].shift(1)

    tr = pd.concat([
        high - low,
        (high - close_prev).abs(),
        (low - close_prev).abs()
    ], axis=1).max(axis=1)

    atr_14 = tr.rolling(14).mean().iloc[-1]
    cierre_ayer = df_diario["Close"].iloc[-1]
    max_ayer = df_diario["High"].iloc[-1]
    return {
        "atr": float(atr_14),
        "vol_prom": float(vol_promedio),
        "cierre_ayer": float(cierre_ayer),
        "max_ayer": float(max_ayer)
    }

def analizar_intradia(modo):
    nivel_1 = []
    nivel_2 = []
    tz_ny = pytz.timezone("America/New_York")

    for ticker in WATCHLIST:
        try:
            tk = yf.Ticker(ticker)
            df_d = tk.history(period="35d", interval="1d")
            base_info = calcular_atr_y_liquidez(df_d)
            if not base_info:
                continue

            df_5m = tk.history(period="5d", interval="5m", prepost=True)
            if df_5m.empty:
                continue

            df_5m.index = df_5m.index.tz_convert(tz_ny)
            hoy_ny = df_5m.index[-1].date()
            df_hoy = df_5m[df_5m.index.date == hoy_ny].copy()
            if df_hoy.empty:
                continue

            precio_actual = float(df_hoy["Close"].iloc[-1])
            if not (10.0 <= precio_actual <= 150.0):
                continue

            cierre_ayer = base_info["cierre_ayer"]
            max_ayer = base_info["max_ayer"]
            vol_prom = base_info["vol_prom"]
            gap_pct = ((precio_actual - cierre_ayer) / cierre_ayer) * 100.0

            hora_actual = df_hoy.index[-1].time()
            vol_hoy = df_hoy["Volume"].sum()
            vols_previos = []
            for d in sorted(set(df_5m.index.date))[:-1]:
                sub = df_5m[(df_5m.index.date == d) & (df_5m.index.time <= hora_actual)]
                if not sub.empty:
                    vols_previos.append(sub["Volume"].sum())
            rvol = (vol_hoy / np.mean(vols_previos)) if vols_previos and np.mean(vols_previos) > 0 else 1.0

            atr = base_info["atr"]
            tp_dist = round(atr * 0.40, 2)
            sl_dist = round(tp_dist / 2.0, 2)
            if sl_dist < 0.08:
                continue

            acciones_por_riesgo = int(RIESGO_MAX_USD // sl_dist)
            acciones_por_bloque = int(BLOQUE_USD // precio_actual)
            acciones = min(acciones_por_riesgo, acciones_por_bloque)
            if acciones < 1:
                continue

            if modo == "PREMARKET":
                item = {
                    "ticker": ticker,
                    "precio": round(precio_actual, 2),
                    "gap": round(gap_pct, 2),
                    "rvol": round(rvol, 2),
                    "atr": round(atr, 2),
                    "max_ayer": round(max_ayer, 2),
                    "acciones": acciones,
                    "tp_dist": tp_dist,
                    "sl_dist": sl_dist,
                    "score": rvol + gap_pct
                }
                if rvol >= 1.5 and gap_pct >= 1.2:
                    nivel_1.append(item)
                elif vol_prom >= 3_000_000 and rvol >= 1.3 and precio_actual >= (max_ayer * 0.995):
                    nivel_2.append(item)

            elif modo == "ORB":
                orb_df = df_hoy.between_time("09:30", "09:44")
                reg_df = df_hoy.between_time("09:30", "16:00").copy()
                if len(orb_df) < 2 or reg_df.empty:
                    continue

                orb_high = float(orb_df["High"].max())
                orb_low = float(orb_df["Low"].min())

                tp_serie = (reg_df["High"] + reg_df["Low"] + reg_df["Close"]) / 3.0
                vwap = float((tp_serie * reg_df["Volume"]).sum() / reg_df["Volume"].sum())
                ema20 = float(df_hoy["Close"].ewm(span=20, adjust=False).mean().iloc[-1])

                if precio_actual >= vwap and precio_actual >= ema20:
                    entrada = round(orb_high + 0.02, 2)
                    item = {
                        "ticker": ticker,
                        "precio": round(precio_actual, 2),
                        "entrada": entrada,
                        "orb_low": round(orb_low, 2),
                        "vwap": round(vwap, 2),
                        "ema20": round(ema20, 2),
                        "rvol": round(rvol, 2),
                        "acciones": acciones,
                        "target": round(entrada + tp_dist, 2),
                        "stop": round(entrada - sl_dist, 2),
                        "score": rvol + (1.0 if precio_actual > orb_high else 0.0)
                    }
                    if rvol >= 1.5:
                        nivel_1.append(item)
                    elif vol_prom >= 3_000_000 and rvol >= 1.3 and precio_actual >= max_ayer:
                        nivel_2.append(item)
        except Exception as e:
            print(f"Error en {ticker}: {e}")

    nivel_1.sort(key=lambda x: x["score"], reverse=True)
    nivel_2.sort(key=lambda x: x["score"], reverse=True)
    return nivel_1, nivel_2

if __name__ == "__main__":
    tz_ny = pytz.timezone("America/New_York")
    hoy_str = datetime.datetime.now(tz_ny).strftime("%m-%d")
    if hoy_str in FERIADOS_NYSE:
        print("Feriado oficial en NYSE/NASDAQ. Sin envío.")
        exit(0)

    tz_mx = pytz.timezone("America/Mexico_City")
    ahora_mx = datetime.datetime.now(tz_mx)
    modo = "PREMARKET" if (ahora_mx.hour == 8 and ahora_mx.minute < 40) or ahora_mx.hour < 8 else "ORB"

    n1, n2 = analizar_intradia(modo)

    if modo == "PREMARKET":
        if n1:
            msg = "🌅 ALERTA PRE-MARKET NIVEL 1 (8:15 AM) — Gap & Go + ATR\n"
            for i, c in enumerate(n1[:3], 1):
                msg += (
                    f"\n{i}) {c['ticker']} (${c['precio']}) | Gap: +{c['gap']}% | RVOL: {c['rvol']}x\n"
                    f"   • ATR: ${c['atr']} (Meta 40%: +${c['tp_dist']} | Stop: -${c['sl_dist']})\n"
                    f"   • Bloque: {c['acciones']} acc. (~${round(c['precio']*c['acciones'], 1)} USD)\n"
                )
            msg += "\n⏳ A las 8:46 AM recibirás los niveles exactos ORB 15 min + VWAP."
            enviar_telegram(msg)
        elif n2:
            msg = "🟡 PRE-MARKET PLAN B (8:15 AM) — Alta Liquidez + Ruptura Máx. Ayer\n"
            for i, c in enumerate(n2[:3], 1):
                msg += (
                    f"\n{i}) {c['ticker']} (${c['precio']}) | Máx. Ayer: ${c['max_ayer']} | RVOL: {c['rvol']}x\n"
                    f"   • ATR: ${c['atr']} (Meta 40%: +${c['tp_dist']} | Stop: -${c['sl_dist']})\n"
                    f"   • Bloque: {c['acciones']} acc. (~${round(c['precio']*c['acciones'], 1)} USD)\n"
                )
            msg += "\n⏳ Vigilar en thinkorswim y esperar confirmación ORB a las 8:45 AM."
            enviar_telegram(msg)
        else:
            enviar_telegram("🌅 PRE-MARKET (8:15 AM): Sin señales Nivel 1 ni Plan B hoy. Mejor esperar apertura.")
    else:
        elegidas = n1 if n1 else n2
        etiqueta = "NIVEL 1" if n1 else "PLAN B (Ruptura Máx. Ayer)"
        if not elegidas:
            enviar_telegram("📉 CONFIRMACIÓN ORB (8:45 AM): Ninguna acción mantiene volumen arriba de VWAP y EMA 20.")
        else:
            msg = f"🚀 NIVELES ORB 15 MIN — {etiqueta} (Listo para thinkorswim)\n"
            for i, c in enumerate(elegidas[:2], 1):
                msg += (
                    f"\n{i}) {c['ticker']} (Actual: ${c['precio']} | RVOL: {c['rvol']}x)\n"
                    f"   • Gatillo Compra (Techo ORB): ${c['entrada']}\n"
                    f"   • Comprar: {c['acciones']} acciones (~${round(c['entrada']*c['acciones'], 1)} USD)\n"
                    f"   • Take-Profit: ${c['target']} | Stop-Loss: ${c['stop']}\n"
                    f"   • Soportes: VWAP ${c['vwap']} | EMA20 ${c['ema20']}\n"
                )
            enviar_telegram(msg)
