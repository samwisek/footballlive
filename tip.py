import json, os, statistics, urllib.request
from datetime import datetime, timezone, timedelta

KEY = os.environ["ODDS_API_KEY"]
BASE = "https://api.the-odds-api.com/v4/sports"
EAT = timezone(timedelta(hours=3))
LEAGUES = ["soccer_epl", "soccer_spain_la_liga", "soccer_italy_serie_a",
           "soccer_germany_bundesliga", "soccer_france_ligue_one",
           "soccer_uefa_champs_league", "soccer_uefa_europa_league",
           "soccer_netherlands_eredivisie", "soccer_portugal_primeira_liga"]

def get(url):
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r)

now = datetime.now(timezone.utc)
today = now.astimezone(EAT).date()
active = {s["key"] for s in get(f"{BASE}/?apiKey={KEY}") if s["active"]}
def load(name, default):
    try:
        with open(name) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default

def save(name, data):
    with open(name, "w") as f:
        json.dump(data, f)

# 1. mark past tips won or lost
results = load("results.json", [])
for league in {r["league"] for r in results if r["result"] == "pending"}:
    try:
        games = {g["id"]: g for g in get(f"{BASE}/{league}/scores/?apiKey={KEY}&daysFrom=3")}
    except OSError:
        continue
    for r in results:
        g = games.get(r["id"])
        if r["result"] == "pending" and g and g["completed"] and g["scores"]:
            goals = {x["name"]: int(x["score"]) for x in g["scores"]}
            mine = goals.pop(r["team"])
            r["result"] = "won" if mine > max(goals.values()) else "lost"

# 2. today's picks and win chances
picks, chances = [], []
for league in LEAGUES:
    if league not in active:
        continue
    for g in get(f"{BASE}/{league}/odds/?apiKey={KEY}&regions=eu&markets=h2h&oddsFormat=decimal"):
        start = datetime.fromisoformat(g["commence_time"].replace("Z", "+00:00"))
        if start <= now or start > now + timedelta(hours=48):
            continue
        prices = {}
        for b in g["bookmakers"]:
            for m in b["markets"]:
                if m["key"] == "h2h":
                    for o in m["outcomes"]:
                        prices.setdefault(o["name"], []).append(o["price"])
        names = [g["home_team"], "Draw", g["away_team"]]
        if not all(n in prices for n in names):
            continue
        mid = [statistics.median(prices[n]) for n in names]
        total = sum(1 / x for x in mid)
        chances.append({"home": names[0], "away": names[2], "start": g["commence_time"],
                        "p": [round(100 / x / total) for x in mid]})
        if start.astimezone(EAT).date() != today:
            continue
        for i in (0, 2):
            odds = round(mid[i], 2)
            if 1.3 <= odds <= 1.5:
                picks.append((odds, start, g, names[i], league))

picks.sort(key=lambda p: (p[0], p[1]))

def show(p):
    odds, start, g, team, _ = p
    return {"match": f'{g["home_team"]} vs {g["away_team"]} ({start.astimezone(EAT):%H:%M})',
            "tip": f"{team} to win", "odds": f"{odds:.2f}"}

# 3. keep a tip already posted today, otherwise post a new one
old = load("tip.json", {})
if not (old.get("date") == str(today) and old.get("odds")):
    if picks:
        odds, start, g, team, league = picks[0]
        save("tip.json", {"date": str(today), **show(picks[0])})
        results.append({"id": g["id"], "league": league, "date": str(today), "team": team,
                        "match": f'{g["home_team"]} vs {g["away_team"]}',
                        "odds": f"{odds:.2f}", "result": "pending"})
    else:
        save("tip.json", {"date": str(today), "match": "No pick today",
                          "tip": "No match fits odds 1.30 to 1.50.", "odds": ""})

slip = load("slip.json", {})
if not (slip.get("date") == str(today) and slip.get("picks")):
    best = picks[:3] if len(picks) > 1 else []
    total = 1
    for p in best:
        total *= p[0]
    save("slip.json", {"date": str(today), "picks": [show(p) for p in best], "total": f"{total:.2f}"})

save("odds.json", chances)
save("results.json", results)
