import requests
import schedule
import time
from datetime import datetime
import os
from collections import defaultdict
import re
import random

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "8665310710:AAHYgOaD5EIO4g3Va1rA0IZfMF8cxguqyIc")
TELEGRAM_CHAT_ID = int(os.environ.get("TELEGRAM_CHAT_ID", "8703014275"))

SCAN_INTERVAL = 3
NB_TOP_TRADERS = 100
PNL_MIN = 50000
PRIX_MIN = 0.10
PRIX_MAX = 0.90
PROFIT_MIN_PCT = 0.15
VOLUME_MIN = 20
SCORE_MIN = 2
MONTE_CARLO_SIMULATIONS = 10000
MONTE_CARLO_TRADES = 100

MOTS_COURTS = [
    "5am-", "5pm-", "10am-", "10pm-", "15am-", "15pm-",
    "5m-", "10m-", "15m-", "5-min", "10-min", "15-min",
    "11:05", "11:10", "11:15", "11:20", "11:25", "11:30",
    "11:35", "11:40", "11:45", "11:50", "11:55"
]

trades_vus = set()
premiere_execution = True
top_wallets = []
trades_par_marche = defaultdict(list)

def envoyer_alerte(message):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": message, "parse_mode": "HTML"}
    try:
        requests.post(url, json=payload, timeout=10)
    except Exception as e:
        print(f"Erreur Telegram: {e}")

def recuperer_top_traders():
    try:
        url = "https://data-api.polymarket.com/v1/leaderboard"
        params = {"limit": NB_TOP_TRADERS}
        response = requests.get(url, params=params, timeout=30)
        data = response.json()
        wallets = []
        for trader in data:
            wallet = trader.get("proxyWallet", "")
            username = trader.get("userName") or wallet[:8]
            pnl = float(trader.get("pnl", 0) or 0)
            vol = float(trader.get("vol", 0) or 0)
            if not wallet or pnl < PNL_MIN:
                continue
            wallets.append({
                "wallet": wallet,
                "username": username,
                "pnl": pnl,
                "vol": vol
            })
        wallets.sort(key=lambda x: x["pnl"], reverse=True)
        print(f"Traders retenus (PnL >= ${PNL_MIN:,}) : {len(wallets)}")
        for w in wallets[:5]:
            print(f"  {w['username']} | PnL: ${w['pnl']:,.0f}")
        return wallets
    except Exception as e:
        print(f"Erreur leaderboard: {e}")
        return []

def recuperer_trades_wallet(wallet, limit=10):
    try:
        url = "https://data-api.polymarket.com/trades"
        params = {"maker": wallet, "limit": limit}
        response = requests.get(url, params=params, timeout=15)
        return response.json()
    except Exception:
        return []

# =============================================
# MONTE CARLO
# =============================================
def analyser_historique_trader(wallet):
    trades = recuperer_trades_wallet(wallet, limit=500)
    if not trades or len(trades) < 10:
        return None

    gains = []
    pertes = []

    for t in trades:
        price = float(t.get("price", 0) or 0)
        side = t.get("side", "").upper()
        if price <= 0 or price >= 1:
            continue

        if side == "BUY":
            profit_possible = (1 - price) / price
            perte_possible = -1.0
            if price >= 0.5:
                gains.append(profit_possible)
            else:
                pertes.append(perte_possible)
        elif side == "SELL":
            profit_possible = price / (1 - price)
            perte_possible = -1.0
            if price <= 0.5:
                gains.append(profit_possible)
            else:
                pertes.append(perte_possible)

    total = len(gains) + len(pertes)
    if total < 10:
        return None

    win_rate = len(gains) / total
    gain_moyen = sum(gains) / len(gains) if gains else 0
    perte_moyenne = abs(sum(pertes) / len(pertes)) if pertes else 1.0

    return {
        "win_rate": win_rate,
        "gain_moyen": gain_moyen,
        "perte_moyenne": perte_moyenne,
        "total_trades": total
    }

def simuler_monte_carlo(stats, capital_initial=1000, pct_par_trade=0.02):
    resultats_finaux = []
    drawdowns_max = []
    ruines = 0

    for _ in range(MONTE_CARLO_SIMULATIONS):
        capital = capital_initial
        capital_max = capital
        drawdown_max = 0

        for _ in range(MONTE_CARLO_TRADES):
            if capital <= 0:
                ruines += 1
                break

            mise = capital * pct_par_trade

            if random.random() < stats["win_rate"]:
                capital += mise * stats["gain_moyen"]
            else:
                capital -= mise * stats["perte_moyenne"]

            if capital > capital_max:
                capital_max = capital

            drawdown = (capital_max - capital) / capital_max
            if drawdown > drawdown_max:
                drawdown_max = drawdown

        resultats_finaux.append(max(capital, 0))
        drawdowns_max.append(drawdown_max)

    resultats_finaux.sort()
    n = len(resultats_finaux)

    return {
        "capital_median": resultats_finaux[n // 2],
        "capital_p10": resultats_finaux[int(n * 0.10)],
        "capital_p90": resultats_finaux[int(n * 0.90)],
        "capital_p5": resultats_finaux[int(n * 0.05)],
        "drawdown_moyen": sum(drawdowns_max) / len(drawdowns_max),
        "drawdown_max": max(drawdowns_max),
        "taux_ruine": ruines / MONTE_CARLO_SIMULATIONS,
        "pct_profitable": len([r for r in resultats_finaux if r > capital_initial]) / n
    }

def trouver_sizing_optimal(stats, capital_initial=1000):
    meilleur_ratio = 0
    meilleur_pct = 0.01

    for pct in [0.01, 0.02, 0.03, 0.05, 0.07, 0.10]:
        resultats = simuler_monte_carlo(stats, capital_initial, pct)
        if resultats["taux_ruine"] < 0.05:
            ratio = resultats["capital_median"] / capital_initial
            if ratio > meilleur_ratio:
                meilleur_ratio = ratio
                meilleur_pct = pct

    return meilleur_pct, meilleur_ratio

def rapport_monte_carlo():
    print(f"\n[{datetime.now().strftime('%H:%M:%S')}] Generation rapport Monte Carlo...")

    if not top_wallets:
        print("Aucun trader charge.")
        return

    message = f"🎲 <b>RAPPORT MONTE CARLO</b>\n"
    message += f"📅 {datetime.now().strftime('%d/%m/%Y')}\n"
    message += f"━━━━━━━━━━━━━━━━━━\n\n"

    top3_analyses = []

    for trader in top_wallets[:10]:
        print(f"  Analyse de {trader['username']}...")
        stats = analyser_historique_trader(trader["wallet"])
        if not stats:
            continue

        sizing_optimal, ratio = trouver_sizing_optimal(stats)
        resultats = simuler_monte_carlo(stats, 1000, sizing_optimal)

        top3_analyses.append({
            "trader": trader,
            "stats": stats,
            "sizing": sizing_optimal,
            "ratio": ratio,
            "resultats": resultats
        })

        time.sleep(0.5)

    top3_analyses.sort(key=lambda x: x["ratio"], reverse=True)

    if not top3_analyses:
        print("Impossible d'analyser les traders.")
        return

    message += f"<b>Analyse des {len(top3_analyses)} meilleurs traders</b>\n\n"

    for i, analyse in enumerate(top3_analyses[:5]):
        trader = analyse["trader"]
        stats = analyse["stats"]
        resultats = analyse["resultats"]
        sizing = analyse["sizing"]

        emoji_rang = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣"][i]

        message += f"{emoji_rang} <b>{trader['username']}</b>\n"
        message += f"   PnL reel : ${trader['pnl']:,.0f}\n"
        message += f"   Win rate : {stats['win_rate']:.0%}\n"
        message += f"   Gain moyen : +{stats['gain_moyen']*100:.0f}%\n"
        message += f"   Trades analyses : {stats['total_trades']}\n\n"
        message += f"   📊 Simulation ({MONTE_CARLO_SIMULATIONS:,} scenarios)\n"
        message += f"   Capital median : ${resultats['capital_median']:,.0f}\n"
        message += f"   Meilleur cas (90%) : ${resultats['capital_p90']:,.0f}\n"
        message += f"   Pire cas (10%) : ${resultats['capital_p10']:,.0f}\n"
        message += f"   Drawdown max : {resultats['drawdown_max']*100:.0f}%\n"
        message += f"   Taux de ruine : {resultats['taux_ruine']*100:.1f}%\n"
        message += f"   % trades profitables : {resultats['pct_profitable']*100:.0f}%\n\n"
        message += f"   💡 Sizing optimal : <b>{sizing*100:.0f}% par trade</b>\n"
        message += f"   Sur $100 capital → <b>${sizing*100:.0f} par trade</b>\n"
        message += f"━━━━━━━━━━━━━━━━━━\n"

    if top3_analyses:
        meilleur = top3_analyses[0]
        message += f"\n🏆 <b>MEILLEUR TRADER A COPIER</b>\n"
        message += f"👤 {meilleur['trader']['username']}\n"
        message += f"💰 Mise recommandee : {meilleur['sizing']*100:.0f}% par trade\n"
        message += f"📈 Gain median attendu sur 100 trades : "
        message += f"+{((meilleur['resultats']['capital_median']/1000)-1)*100:.0f}%\n"

    envoyer_alerte(message)
    print("  Rapport Monte Carlo envoye sur Telegram !")

# =============================================
# COPY TRADING
# =============================================
def calculer_tp_sl(prix, side):
    if side == "BUY":
        take_profit = min(round(prix + (prix * 0.30), 2), 0.95)
        stop_loss = max(round(prix - (prix * 0.12), 2), 0.01)
    else:
        take_profit = max(round(prix - (prix * 0.30), 2), 0.05)
        stop_loss = min(round(prix + (prix * 0.12), 2), 0.99)
    return take_profit, stop_loss

def calculer_score(trader_info, nb_traders_meme_marche, prix, valeur):
    score = 0
    if trader_info["pnl"] >= 200000:
        score += 2
    elif trader_info["pnl"] >= 50000:
        score += 1
    if nb_traders_meme_marche >= 3:
        score += 2
    elif nb_traders_meme_marche == 2:
        score += 1
    if valeur >= 500:
        score += 1
    if 0.20 <= prix <= 0.70:
        score += 1
    return min(score, 5)

def est_court_terme(title):
    title_lower = title.lower()
    for mot in MOTS_COURTS:
        if mot in title_lower:
            return True
    if re.search(r'\d+:\d+[ap]m-\d+:\d+[ap]m', title_lower):
        return True
    return False

def analyser_trade(trade, trader_info):
    try:
        trade_id = trade.get("transactionHash", "") or trade.get("id", "")
        if not trade_id or trade_id in trades_vus:
            return
        trades_vus.add(trade_id)

        side = trade.get("side", "").upper()
        if side not in ["BUY", "SELL"]:
            return

        size = float(trade.get("size", 0) or 0)
        price = float(trade.get("price", 0) or 0)
        valeur = round(size * price, 2)
        outcome = trade.get("outcome", "")
        market_slug = trade.get("eventSlug") or trade.get("slug", "") or ""
        market_title = trade.get("title", "") or "Marche inconnu"

        if price < PRIX_MIN or price > PRIX_MAX:
            return
        if side == "BUY":
            profit_pct = (1 - price) / price
        else:
            profit_pct = price / (1 - price)
        if profit_pct < PROFIT_MIN_PCT:
            return
        if valeur < VOLUME_MIN:
            return
        if est_court_terme(market_title):
            return

        trades_par_marche[market_slug].append({
            "trader": trader_info["username"],
            "side": side,
            "outcome": outcome,
            "price": price,
            "valeur": valeur
        })

        traders_uniques = len(set(t["trader"] for t in trades_par_marche[market_slug]))
        take_profit, stop_loss = calculer_tp_sl(price, side)
        score = calculer_score(trader_info, traders_uniques, price, valeur)

        if score < SCORE_MIN:
            return

        etoiles = "⭐" * score + "☆" * (5 - score)

        if side == "BUY":
            emoji = "🟢"
            action = "ACHAT"
        else:
            emoji = "🔴"
            action = "VENTE"

        convergence = ""
        if traders_uniques >= 2:
            convergence = f"🔥 <b>{traders_uniques} TOP TRADERS SUR CE MARCHE</b>\n"

        message = f"{emoji} <b>COPY TRADE</b> {etoiles}\n"
        message += f"━━━━━━━━━━━━━━━━━━\n"
        message += convergence
        message += f"👤 <b>{trader_info['username']}</b>\n"
        message += f"💰 PnL total : ${trader_info['pnl']:,.0f}\n\n"
        message += f"📋 <b>{market_title}</b>\n"
        message += f"💡 Action : <b>{action} {outcome}</b>\n"
        message += f"📈 Prix entree : {price*100:.1f}%\n"
        message += f"💵 Montant trader : ${valeur:,.0f}\n\n"
        message += f"✅ Take Profit : {take_profit*100:.1f}%\n"
        message += f"🛑 Stop Loss : {stop_loss*100:.1f}%\n"
        message += f"🎯 Profit potentiel : +{profit_pct*100:.0f}%\n\n"
        message += f"🔗 polymarket.com/event/{market_slug}\n"
        message += f"⏰ {datetime.now().strftime('%H:%M:%S')}"

        envoyer_alerte(message)
        print(f"  ✅ {action} {outcome} | {trader_info['username']} | ${valeur:,.0f} | Score:{score}/5")

    except Exception as e:
        print(f"Erreur analyse: {e}")

def scanner_wallets():
    global premiere_execution
    if not top_wallets:
        charger_wallets()
        return
    print(f"\n[{datetime.now().strftime('%H:%M:%S')}] Scan {len(top_wallets)} wallets...")
    if premiere_execution:
        trades_vus.clear()
        premiere_execution = False
    nouveaux = 0
    for trader in top_wallets:
        trades = recuperer_trades_wallet(trader["wallet"])
        for trade in trades:
            trade_id = trade.get("transactionHash", "") or trade.get("id", "")
            if trade_id and trade_id not in trades_vus:
                analyser_trade(trade, trader)
                nouveaux += 1
        time.sleep(0.3)
    if nouveaux == 0:
        print("  Aucun nouveau trade detecte")
    else:
        print(f"  {nouveaux} nouveau(x) trade(s) detecte(s)")

def charger_wallets():
    global top_wallets
    print("Chargement du leaderboard...")
    top_wallets = recuperer_top_traders()
    if top_wallets:
        message = f"🏆 <b>BOT COPY TRADING V3</b>\n\n"
        message += f"👥 {len(top_wallets)} traders retenus\n"
        message += f"💰 PnL minimum : ${PNL_MIN:,}\n"
        message += f"📈 Zone prix : {PRIX_MIN:.0%} - {PRIX_MAX:.0%}\n"
        message += f"🎯 Profit min : {PROFIT_MIN_PCT:.0%}\n"
        message += f"⭐ Score min : {SCORE_MIN}/5\n"
        message += f"🎲 Monte Carlo : {MONTE_CARLO_SIMULATIONS:,} simulations\n"
        message += f"⏱ Scan toutes les {SCAN_INTERVAL} min\n\n"
        message += f"<b>Top 5 traders :</b>\n"
        for t in top_wallets[:5]:
            message += f"• {t['username']} | PnL: ${t['pnl']:,.0f}\n"
        envoyer_alerte(message)

print("=" * 45)
print("  BOT COPY TRADING V3 + MONTE CARLO")
print(f"  Top {NB_TOP_TRADERS} traders | PnL min ${PNL_MIN:,}")
print(f"  Prix : {PRIX_MIN:.0%} - {PRIX_MAX:.0%}")
print(f"  Profit min : {PROFIT_MIN_PCT:.0%}")
print(f"  Monte Carlo : {MONTE_CARLO_SIMULATIONS:,} simulations")
print("=" * 45)
print()

charger_wallets()
rapport_monte_carlo()

schedule.every(24).hours.do(charger_wallets)
schedule.every(24).hours.do(rapport_monte_carlo)
schedule.every(SCAN_INTERVAL).minutes.do(scanner_wallets)
scanner_wallets()

while True:
    schedule.run_pending()
    time.sleep(30)