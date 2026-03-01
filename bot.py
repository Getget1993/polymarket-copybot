import requests
import schedule
import time
import json
from datetime import datetime, timezone
from collections import defaultdict

TELEGRAM_TOKEN = "8665310710:AAHYgOaD5EIO4g3Va1rA0IZfMF8cxguqyIc"
TELEGRAM_CHAT_ID = 8703014275

SCAN_INTERVAL = 3
VOLUME_MIN_TRADE = 100
NB_TOP_TRADERS = 20

# Historique des trades deja vus
trades_vus = set()
# Wallets surveilles
top_wallets = []

def envoyer_alerte(message):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": message, "parse_mode": "HTML"}
    try:
        requests.post(url, json=payload, timeout=10)
    except Exception as e:
        print(f"Erreur Telegram: {e}")

# =============================================
# RECUPERER LE LEADERBOARD
# =============================================
def recuperer_top_traders():
    try:
        url = "https://data-api.polymarket.com/leaderboard"
        params = {
            "limit": NB_TOP_TRADERS,
            "offset": 0,
            "window": "monthly"
        }
        response = requests.get(url, params=params, timeout=30)
        data = response.json()

        wallets = []
        for trader in data:
            wallet = trader.get("proxyWallet") or trader.get("address", "")
            username = trader.get("name") or trader.get("pseudonym") or wallet[:8]
            pnl = float(trader.get("pnl", 0) or 0)
            win_rate = float(trader.get("winRate", 0) or 0)

            if wallet:
                wallets.append({
                    "wallet": wallet,
                    "username": username,
                    "pnl": pnl,
                    "win_rate": win_rate
                })

        print(f"Top traders charges : {len(wallets)}")
        for w in wallets[:5]:
            print(f"  {w['username']} | WR: {w['win_rate']:.0%} | PnL: ${w['pnl']:,.0f}")

        return wallets

    except Exception as e:
        print(f"Erreur leaderboard: {e}")
        return []

# =============================================
# SURVEILLER LES TRADES D UN WALLET
# =============================================
def recuperer_trades_wallet(wallet):
    try:
        url = "https://data-api.polymarket.com/trades"
        params = {
            "maker": wallet,
            "limit": 10
        }
        response = requests.get(url, params=params, timeout=15)
        return response.json()
    except Exception:
        return []

# =============================================
# ANALYSER UN TRADE
# =============================================
def analyser_trade(trade, trader_info):
    try:
        trade_id = trade.get("id", "") or trade.get("transactionHash", "")
        if trade_id in trades_vus:
            return
        trades_vus.add(trade_id)

        # Infos du trade
        side = trade.get("side", "").upper()
        size = float(trade.get("size", 0) or 0)
        price = float(trade.get("price", 0) or 0)
        valeur = round(size * price, 2)
        outcome = trade.get("outcome", "")
        market_slug = trade.get("market", "") or ""

        # Ignorer les petits trades
        if valeur < VOLUME_MIN_TRADE:
            return

        # Determiner le type de signal
        if side == "BUY":
            emoji = "🟢"
            action = "ACHAT"
        else:
            emoji = "🔴"
            action = "VENTE"

        # Construire le message
        message = f"{emoji} <b>COPY TRADE DETECTE</b>\n"
        message += f"━━━━━━━━━━━━━━━━━━\n"
        message += f"👤 Trader : <b>{trader_info['username']}</b>\n"
        message += f"📊 Win Rate : {trader_info['win_rate']:.0%}\n"
        message += f"💰 PnL total : ${trader_info['pnl']:,.0f}\n\n"
        message += f"📋 Action : <b>{action} {outcome}</b>\n"
        message += f"💵 Montant : ${valeur:,.0f}\n"
        message += f"📈 Prix : {price*100:.1f}%\n"
        message += f"📦 Parts : {size:,.0f}\n"

        if market_slug:
            message += f"\n🔗 polymarket.com/event/{market_slug}\n"

        message += f"\n⏰ {datetime.now().strftime('%H:%M:%S')}"
        message += f"\n⚠️ Toujours verifier avant de copier"

        envoyer_alerte(message)
        print(f"  Signal copy trade : {action} {outcome} par {trader_info['username']} (${valeur:,.0f})")

    except Exception as e:
        print(f"Erreur analyse trade: {e}")

# =============================================
# SCANNER LES WALLETS
# =============================================
def scanner_wallets():
    if not top_wallets:
        print("Aucun wallet charge, rechargement...")
        charger_wallets()
        return

    print(f"\n[{datetime.now().strftime('%H:%M:%S')}] Scan {len(top_wallets)} wallets...")
    nouveaux = 0

    for trader in top_wallets:
        trades = recuperer_trades_wallet(trader["wallet"])
        for trade in trades:
            trade_id = trade.get("id", "") or trade.get("transactionHash", "")
            if trade_id and trade_id not in trades_vus:
                analyser_trade(trade, trader)
                nouveaux += 1
        time.sleep(0.5)

    if nouveaux == 0:
        print(f"  Aucun nouveau trade detecte")
    else:
        print(f"  {nouveaux} nouveau(x) trade(s) detecte(s)")

# =============================================
# CHARGER LES WALLETS AU DEMARRAGE
# =============================================
def charger_wallets():
    global top_wallets
    print("Chargement du leaderboard...")
    top_wallets = recuperer_top_traders()

    if top_wallets:
        message = f"🏆 <b>BOT COPY TRADING ACTIF</b>\n\n"
        message += f"Surveillance de {len(top_wallets)} top traders\n"
        message += f"Scan toutes les {SCAN_INTERVAL} minutes\n\n"
        message += f"<b>Top 5 traders surveilles :</b>\n"
        for t in top_wallets[:5]:
            message += f"• {t['username']} | WR: {t['win_rate']:.0%} | PnL: ${t['pnl']:,.0f}\n"
        envoyer_alerte(message)

# =============================================
# LANCEMENT
# =============================================
print("=" * 45)
print("  BOT COPY TRADING POLYMARKET")
print(f"  Top {NB_TOP_TRADERS} traders surveilles")
print(f"  Scan toutes les {SCAN_INTERVAL} minutes")
print(f"  Seuil minimum par trade : ${VOLUME_MIN_TRADE}")
print("=" * 45)
print()

charger_wallets()

# Recharger le leaderboard toutes les 24h
schedule.every(24).hours.do(charger_wallets)
schedule.every(SCAN_INTERVAL).minutes.do(scanner_wallets)

# Premier scan immediat
scanner_wallets()

while True:
    schedule.run_pending()
    time.sleep(30)
```