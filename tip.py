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
picks = []

for league in LEAGUES:
    if league not in active:
        continue
    for g in get(f"{BASE}/{league}/odds/?apiKey={KEY}&regions=eu&markets=h2h&oddsFormat=decimal"):
        start = datetime.fromisoformat(g["commence_time"].replace("Z", "+00:00"))
        if start <= now or start.astimezone(EAT).date() != today:
            continue
        for team in (g["home_team"], g["away_team"]):
            prices = [o["price"] for b in g["bookmakers"] for m in b["markets"]
                      if m["key"] == "h2h" for o in m["outcomes"] if o["name"] == team]
            if not prices:
                continue
            odds = round(statistics.median(prices), 2)
            if 1.3 <= odds <= 1.5:
                picks.append((odds, start, g, team))

tip = {"date": str(today), "match": "", "tip": "", "odds": ""}
if picks:
    odds, start, g, team = min(picks, key=lambda p: (p[0], p[1]))
    tip["match"] = f'{g["home_team"]} vs {g["away_team"]} ({start.astimezone(EAT):%H:%M})'
    tip["tip"] = f"{team} to win"
    tip["odds"] = f"{odds:.2f}"
else:
    tip["match"] = "No pick today"
    tip["tip"] = "No match fits odds 1.30 to 1.50."

with open("tip.json", "w") as f:
    json.dump(tip, f)
print(tip)
