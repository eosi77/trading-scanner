import os
import csv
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
ARCHIVO_CSV = "bitacora_bot.csv"

# Feriados principales de NYSE/NASDAQ (MM-DD)
FERIADOS_NYSE = {
    "01-01", "01-19", "01-20", "02-16", "02-17", "04-03", "05-25",
    "06-19", "07-03", "07-04", "09-07", "11-26", "12-25"
}

def enviar_telegram(mensaje):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("Faltan credenciales:\n", mensaje)
        return
    base = "https://" + "api.telegram.org/bot"
    url = base + TELEGRAM_TOKEN + "/sendMessage"
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": mensaje}
    resp = requests.post(url, json=payload)
    print("Respuesta Telegram:", resp.status_code)

def guardar_en_csv(fecha_str, etiqueta, contexto_spy, lista_senales):
    archivo_existe = os.path.isfile(ARCHIVO_CSV)
    with open(ARCHIVO_CSV, mode="a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if not archivo_existe:
            writer.writerow([
                "Fecha_NY", "Tipo", "Contexto_SPY", "Ticker", "Precio_Actual",
                "Entrada_ORB", "Take_Profit", "Stop_Loss", "Acciones",
                "RVOL", "VWAP", "EMA20", "Earnings"
            ])
        for c in lista_senales:
            writer.writerow([
                fecha_str, etiqueta, contexto_spy, c["ticker"], c["precio"],
                c["entrada"], c["target"], c["stop"], c["acciones"],
                c["rvol"], c["vwap"], c["ema20"], "SI" if c["earnings"] else "NO"
            ])

def verificar_spy_vwap():
    try:
        spy_df = yf.Ticker("SPY").history(period="1d", interval="5m")
        if not spy_df.empty and spy_df["Volume"].sum() > 0:
            tp_spy = (spy_df["High"] + spy_df["Low"] + spy_df["Close"]) / 3.0
            vwap_spy = float((tp_spy * spy_df["Volume"]).sum() / spy_df["Volume"].sum())
            precio_spy = float(spy_df["Close"].iloc[-1])
            if precio_spy >= vwap_spy:
                return True, f"ALCISTA (${precio_spy:.2f} >= VWAP ${vwap_spy:.2f})"
            else:
                return False, f"BAJISTA (${precio_spy:.2f} < VWAP ${vwap_spy:.2f}) ⚠️ Precaución"
    except Exception as e:
        print(f"Error consultando SPY: {e}")
    return True, "NEUTRAL (Sin datos intradía SPY)"

def revisar_earnings(tk, hoy_date):
    try:
        cal = tk.calendar
        if isinstance(cal, dict) and "Earnings Date" in cal:
            fechas = cal["Earnings Date"]
            for f in fechas:
                f_date = f.date() if hasattr(f, "date") else f
                if abs((f_date - hoy_date).days) <= 1:
                    return True
    except Exception:
        pass
    return False

def calcular_atr_y_liquidez(df_diario):
    if len(df_diario) < 21:
        return None
    vol_promedio = df_diario["Volume"].iloc[-21:-1].mean()
    if vol_promedio < 2_000_000:
        return None

    cierre_ayer = float(df_diario["Close"].iloc[-1])
    sma_20 = float(df_diario["Close"].rolling(20).mean().iloc[-1])

    # Filtro Minervini/Tudor Jones: tendencia diaria alcista sobre SMA 20
    if cierre_ayer < sma_20:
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
    max_ayer = float(df_diario["High"].iloc[-1])

    return {
        "atr": float(atr_14),
        "vol_prom": float(vol_promedio),
        "cierre_ayer": cierre_ayer,
        "max_ayer": max_ayer
    }

def analizar_intradia(modo):
    nivel_1 = []
    nivel_2 = []
    tz_ny = pytz.timezone("America/New_York")
    hoy_date = datetime.datetime.now(tz_ny).date()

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

            # Calibración ATR con protección mínima de 0.4% del precio contra ruido
            atr = base_info["atr"]
            tp_dist = round(atr * 0.40, 2)
            sl_dist = round(tp_dist / 2.0, 2)
            sl_minimo = round(precio_actual * 0.004, 2)
            if sl_dist < max(0.08, sl_minimo):
                continue

            acciones_por_riesgo = int(RIESGO_MAX_USD // sl_dist)
            acciones_por_bloque = int(BLOQUE_USD // precio_actual)
            acciones = min(acciones_por_riesgo, acciones_por_bloque)
            if acciones < 1:
                continue

            hora_actual = df_hoy.index[-1].time()

            if modo == "PREMARKET":
                vol_hoy = float(df_hoy["Volume"].sum())
                if vol_hoy < 50_000:
                    continue

                vols_previos = []
                for d in sorted(set(df_5m.index.date))[:-1]:
                    sub = df_5m[(df_5m.index.date == d) & (df_5m.index.time <= hora_actual)]
                    if not sub.empty and sub["Volume"].sum() > 0:
                        vols_previos.append(sub["Volume"].sum())
                rvol = (vol_hoy / np.mean(vols_previos)) if vols_previos else 1.5

                if (rvol >= 1.5 and (1.2 <= gap_pct <= 8.0)) or (
                    vol_prom >= 3_000_000 and precio_actual >= (max_ayer * 0.995) and gap_pct <= 8.0
                ):
                    tiene_earnings = revisar_earnings(tk, hoy_date)
                    item = {
                        "ticker": ticker,
                        "precio": round(precio_actual, 2),
                        "gap": round(gap_pct, 2),
                        "rvol": round(rvol, 2),
                        "vol_pre": int(vol_hoy),
                        "atr": round(atr, 2),
                        "max_ayer": round(max_ayer, 2),
                        "acciones": acciones,
                        "tp_dist": tp_dist,
                        "sl_dist": sl_dist,
                        "earnings": tiene_earnings,
                        "score": rvol + gap_pct
                    }
                    if rvol >= 1.5 and (1.2 <= gap_pct <= 8.0):
                        nivel_1.append(item)
                    else:
                        nivel_2.append(item)

            elif modo == "ORB":
                orb_df = df_hoy.between_time("09:30", "09:44")
                reg_df = df_hoy.between_time("09:30", "16:00").copy()
                if len(orb_df) < 2 or reg_df.empty or reg_df["Volume"].sum() == 0:
                    continue

                vol_reg_hoy = float(reg_df["Volume"].sum())
                vols_reg_previos = []
                for d in sorted(set(df_5m.index.date))[:-1]:
                    sub = df_5m[df_5m.index.date == d].between_time("09:30", hora_actual.strftime("%H:%M"))
                    if not sub.empty and sub["Volume"].sum() > 0:
                        vols_reg_previos.append(sub["Volume"].sum())
                rvol = (vol_reg_hoy / np.mean(vols_reg_previos)) if vols_reg_previos else 1.0

                orb_high = float(orb_df["High"].max())
                orb_low = float(orb_df["Low"].min())

                tp_serie = (reg_df["High"] + reg_df["Low"] + reg_df["Close"]) / 3.0
                vwap = float((tp_serie * reg_df["Volume"]).sum() / reg_df["Volume"].sum())
                ema20 = float(df_hoy["Close"].ewm(span=20, adjust=False).mean().iloc[-1])

                if precio_actual >= vwap and precio_actual >= ema20 and gap_pct <= 8.5:
                    if rvol >= 1.5 or (vol_prom >= 3_000_000 and rvol >= 1.3 and precio_actual >= max_ayer):
                        tiene_earnings = revisar_earnings(tk, hoy_date)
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
                            "earnings": tiene_earnings,
                            "score": rvol + (1.0 if precio_actual > orb_high else 0.0)
                        }
                        if rvol >= 1.5:
                            nivel_1.append(item)
                        else:
                            nivel_2.append(item)
        except Exception as e:
            print(f"Error en {ticker}: {e}")

    nivel_1.sort(key=lambda x: x["score"], reverse=True)
    nivel_2.sort(key=lambda x: x["score"], reverse=True)
    return nivel_1, nivel_2

if __name__ == "__main__":
    tz_ny = pytz.timezone("America/New_York")
    ahora_ny = datetime.datetime.now(tz_ny)
    sello_hora = ahora_ny.strftime("%d/%m %H:%M NY")

    if ahora_ny.weekday() >= 5:
        print("Fin de semana: mercado cerrado. Sin envío.")
        exit(0)

    hoy_str = ahora_ny.strftime("%m-%d")
    if hoy_str in FERIADOS_NYSE:
        print("Feriado oficial en NYSE/NASDAQ. Sin envío.")
        exit(0)
    es_manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    en_ventana_pre = (ahora_ny.hour == 9 and 10 <= ahora_ny.minute <= 29)
    en_ventana_orb = (ahora_ny.hour == 9 and ahora_ny.minute >= 45) or (ahora_ny.hour == 10 and ahora_ny.minute <= 15)

    if not es_manual and not (en_ventana_pre or en_ventana_orb):
        print(f"Fuera de ventana NY ({sello_hora}) por cambio de horario estacional. Sin envío.")
        exit(0)
    modo = "PREMARKET" if (ahora_ny.hour == 9 and ahora_ny.minute < 45) or ahora_ny.hour < 9 else "ORB"
    n1, n2 = analizar_intradia(modo)

    if modo == "PREMARKET":
        if n1:
            msg = f"🌅 PRE-MARKET NIVEL 1 ({sello_hora}) — Gap & Go + 5 Traders\n"
            for i, c in enumerate(n1[:5], 1):
                aviso_earn = " ⚠️ EARNINGS" if c["earnings"] else ""
                msg += (
                    f"\n{i}) {c['ticker']}{aviso_earn} (${c['precio']}) | Gap: +{c['gap']}% | Vol Pre: {c['vol_pre']:,}\n"
                    f"   • ATR: ${c['atr']} (Meta 40%: +${c['tp_dist']} | Stop: -${c['sl_dist']})\n"
                    f"   • Bloque: {c['acciones']} acc. (~${round(c['precio']*c['acciones'], 1)} USD)\n"
                )
            msg += "\n⏳ A las 9:46 AM NY (8:46 AM MX) recibirás niveles exactos ORB + VWAP."
            enviar_telegram(msg)
        elif n2:
            msg = f"🟡 PRE-MARKET PLAN B ({sello_hora}) — Liquidez + Ruptura Máx. Ayer\n"
            for i, c in enumerate(n2[:5], 1):
                aviso_earn = " ⚠️ EARNINGS" if c["earnings"] else ""
                msg += (
                    f"\n{i}) {c['ticker']}{aviso_earn} (${c['precio']}) | Máx. Ayer: ${c['max_ayer']} | Vol Pre: {c['vol_pre']:,}\n"
                    f"   • ATR: ${c['atr']} (Meta 40%: +${c['tp_dist']} | Stop: -${c['sl_dist']})\n"
                    f"   • Bloque: {c['acciones']} acc. (~${round(c['precio']*c['acciones'], 1)} USD)\n"
                )
            msg += "\n⏳ Vigilar en thinkorswim y esperar confirmación ORB 15 min."
            enviar_telegram(msg)
        else:
            enviar_telegram(f"🌅 PRE-MARKET ({sello_hora}): Sin señales Nivel 1 ni Plan B hoy. Esperar apertura.")
    else:
        _, contexto_spy = verificar_spy_vwap()
        elegidas = n1 if n1 else n2
        etiqueta = "NIVEL 1" if n1 else "PLAN B (Ruptura Máx. Ayer)"
        if not elegidas:
            enviar_telegram(f"📉 CONFIRMACIÓN ORB ({sello_hora}) | SPY: {contexto_spy}\nNinguna acción mantiene volumen arriba de VWAP y EMA 20.")
        else:
            top_2 = elegidas[:5]
            guardar_en_csv(sello_hora, etiqueta, contexto_spy, top_2)
            msg = f"🚀 NIVELES ORB 15 MIN — {etiqueta} ({sello_hora})\n📊 Mercado SPY: {contexto_spy}\n"
            for i, c in enumerate(top_2, 1):
                aviso_earn = " ⚠️ EARNINGS" if c["earnings"] else ""
                msg += (
                    f"\n{i}) {c['ticker']}{aviso_earn} (Actual: ${c['precio']} | RVOL: {c['rvol']}x)\n"
                    f"   • Gatillo Compra (Techo ORB): ${c['entrada']}\n"
                    f"   • Comprar: {c['acciones']} acciones (~${round(c['entrada']*c['acciones'], 1)} USD)\n"
                    f"   • Take-Profit: ${c['target']} | Stop-Loss: ${c['stop']}\n"
                    f"   • Soportes: VWAP ${c['vwap']} | EMA20 ${c['ema20']}\n"
                )
            enviar_telegram(msg)
