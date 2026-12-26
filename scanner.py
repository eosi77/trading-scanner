import os
import requests
import yfinance as yf
import pandas as pd

WATCHLIST = [
    "SOFI", "PLTR", "INTC", "F", "BAC", "AAL", "CCL", "RKLB", "SNAP", "PFE",
    "NIO", "LCID", "UBER", "DKNG", "MARA", "RIOT", "COIN", "HOOD", "XYZ", "PYPL",
    "AMD", "MU", "T", "VZ", "GM", "DAL", "UAL", "WBD", "PARA", "KO"
]

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
CAPITAL_BLOQUE = 333.0
RIESGO_MAX_USD = 10.0

def calcular_rsi(series, period=2):
    delta = series.diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
    rs = gain / loss
    return 100 - (100 / (1 + rs))

def analizar_mercado():
    sugerencias = []

    for ticker in WATCHLIST:
        try:
            df = yf.download(ticker, period="1y", interval="1d", progress=False)
            if df.empty or len(df) < 200:
                continue

            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)

            cierre_ayer = float(df["Close"].iloc[-1])
            
            if not (15.0 <= cierre_ayer <= 80.0):
                continue

            df["SMA20"] = df["Close"].rolling(20).mean()
            df["EMA20"] = df["Close"].ewm(span=20, adjust=False).mean()
            df["SMA50"] = df["Close"].rolling(50).mean()
            df["SMA150"] = df["Close"].rolling(150).mean()
            df["SMA200"] = df["Close"].rolling(200).mean()
            df["VOL50"] = df["Volume"].rolling(50).mean()
            df["RSI2"] = calcular_rsi(df["Close"], 2)
            df["RANGO"] = df["High"] - df["Low"]

            hoy = df.iloc[-1]
            ayer = df.iloc[-2]
            max_52s = df["High"].max()

            estrategias_cumplidas = []

            if (hoy["Close"] > hoy["SMA50"] > hoy["SMA150"] > hoy["SMA200"]) and (hoy["Close"] >= max_52s * 0.85):
                estrategias_cumplidas.append("Minervini (Tendencia)")

            if (hoy["Close"] > ayer["Close"]) and (hoy["Volume"] > hoy["VOL50"] * 1.5):
                estrategias_cumplidas.append("O'Neil (Volumen +50%)")

            if (hoy["Close"] > hoy["SMA50"]) and (hoy["Low"] <= hoy["EMA20"] * 1.01) and (hoy["Close"] >= hoy["EMA20"]):
                estrategias_cumplidas.append("Raschke (Rebote EMA20)")

            if (hoy["Close"] > hoy["SMA200"]) and (hoy["RSI2"] < 10):
                estrategias_cumplidas.append("Connors (RSI2 < 10)")

            if hoy["RANGO"] == df["RANGO"].tail(7).min():
                estrategias_cumplidas.append("Tudor Jones (Compresión NR7)")

            if estrategias_cumplidas:
                acciones_comprar = int(CAPITAL_BLOQUE // cierre_ayer)
                stop_loss = round(cierre_ayer - (RIESGO_MAX_USD / max(acciones_comprar, 1)), 2)
                take_profit = round(cierre_ayer + ((RIESGO_MAX_USD * 2) / max(acciones_comprar, 1)), 2)

                sugerencias.append({
                    "ticker": ticker,
                    "precio": round(cierre_ayer, 2),
                    "puntos": len(estrategias_cumplidas),
                    "estrategias": ", ".join(estrategias_cumplidas),
                    "acciones": acciones_comprar,
                    "stop": stop_loss,
                    "target": take_profit
                })

        except Exception as e:
            print(f"Error con {ticker}: {e}")

    sugerencias.sort(key=lambda x: x["puntos"], reverse=True)
    return sugerencias[:5]

def enviar_telegram(mensaje):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print(mensaje)
        return
    base = "https://" + "api.telegram.org/bot"
    url = base + TELEGRAM_TOKEN + "/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": mensaje

    }
    resp = requests.post(url, json=payload)
    print("Respuesta Telegram:", resp.status_code, resp.text)

if __name__ == "__main__":
    resultados = analizar_mercado()
    if not resultados:
        enviar_telegram("📉 Radar de Mercado: Ninguna acción de tu lista cumplió las 5 estrategias hoy. Mejor esperar.")
    else:
        top_2 = resultados[:2]
        respaldo = resultados[2:5]

        texto = "⭐ ENFOQUE PRINCIPAL PARA HOY (Vigilar 8:30 a.m.)\n"
        for i, item in enumerate(top_2, 1):
            texto += (
                f"\n{i}) {item['ticker']} (${item['precio']}) — {item['puntos']} estrategia(s)\n"
                f"   • Estrategias: {item['estrategias']}\n"
                f"   • Plan ($1,000 USD): Comprar {item['acciones']} acciones\n"
                f"   • Take-Profit: ${item['target']} (+$20) | Stop-Loss: ${item['stop']} (-$10)\n"
            )

        if respaldo:
            texto += "\n📋 OPCIONES DE RESPALDO:\n"
            for item in respaldo:
                texto += f"• {item['ticker']} (${item['precio']}) — {item['estrategias']} | {item['acciones']} acc.\n"

        texto += "\n⏰ Espera a las 8:45 a.m. (fin del rango de 15 min) y confirma arriba de EMA 20 antes de entrar."
        enviar_telegram(texto)
