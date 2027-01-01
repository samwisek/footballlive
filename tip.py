import json, math, os, statistics, unicodedata, urllib.request
from datetime import datetime, timezone, timedelta

EAT = timezone(timedelta(hours=3))
now = datetime.now(timezone.utc)
today = str(now.astimezone(EAT).date())

def load(name, default):
    try:
        with open(name) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default

def save(name, data):
    with open(name, "w") as f:
        json.dump(data, f)

KEY = os.environ["ODDS_API_KEY"]
BASE = "https://api.the-odds-api.com/v4/sports"
LEAGUES = {"soccer_epl": "eng.1", "soccer_spain_la_liga": "esp.1",
           "soccer_italy_serie_a": "ita.1", "soccer_germany_bundesliga": "ger.1",
           "soccer_france_ligue_one": "fra.1", "soccer_efl_champ": "eng.2",
           "soccer_uefa_champs_league": "uefa.champions",
           "soccer_uefa_europa_league": "uefa.europa",
           "soccer_netherlands_eredivisie": "ned.1",
           "soccer_portugal_primeira_liga": "por.1"}

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

def when(g):
    return datetime.fromisoformat(g["commence_time"].replace("Z", "+00:00"))

def norm(n):
    n = unicodedata.normalize("NFD", n).encode("ascii", "ignore").decode().lower()
    words = n.replace("&", "and").split()
    return "".join(w for w in words if w not in ("fc", "afc", "cf", "sc", "ac", "as"))

def team_records(code):
    """goals scored and conceded per game, from the league table"""
    try:
        data = get(f"https://site.api.espn.com/apis/v2/sports/soccer/{code}/standings")
        out = {}
        for group in data.get("children", []):
            for e in group["standings"]["entries"]:
                s = {x["name"]: x.get("value") for x in e["stats"]}
                gp = s.get("gamesPlayed") or 0
                if gp >= 6:
                    out[norm(e["team"]["displayName"])] = (s["pointsFor"] / gp, s["pointsAgainst"] / gp)
        return out
    except Exception as err:
        print("no table for", code, err)
        return {}

def find(records, name):
    n = norm(name)
    return next((v for k, v in records.items() if k in n or n in k), None)

def model(records, home, away):
    """chance of each outcome from scoring records (Poisson)"""
    h, a = find(records, home), find(records, away)
    if not h or not a:
        return None
    avg = sum(v[0] for v in records.values()) / len(records)
    xh = h[0] * a[1] / avg * 1.1
    xa = a[0] * h[1] / avg * 0.9
    p = lambda x, k: math.exp(-x) * x ** k / math.factorial(k)
    grid = {(i, j): p(xh, i) * p(xa, j) for i in range(10) for j in range(10)}
    total = sum(grid.values())
    return lambda kind: sum(v for (i, j), v in grid.items() if hit(kind, i, j)) / total

def hit(kind, h, a):
    if kind[0] in "ou":
        return h + a > float(kind[1:]) if kind[0] == "o" else h + a < float(kind[1:])
    return {"h": h > a, "a": a > h, "1x": h >= a, "x2": a >= h}[kind]

def slip_fingerprint(slips):
    normalized = []
    for slip in slips:
        item = dict(slip)
        item["picks"] = [
            {key: value for key, value in pick.items() if key != "result"}
            for pick in slip.get("picks", [])
        ]
        normalized.append(item)
    return json.dumps(normalized, sort_keys=True)

active = {s["key"] for s in get(f"{BASE}/?apiKey={KEY}") if s["active"]}

# Keep each distinct published slip set so daily refreshes do not erase old picks.
slip_history = load("slip-history.json", [])
if not isinstance(slip_history, list):
    raise ValueError("slip-history.json must contain a list")
current_slip = load("slip.json", {})
if current_slip.get("date") and current_slip.get("slips"):
    fingerprint = slip_fingerprint(current_slip["slips"])
    if not any(
        entry.get("date") == current_slip["date"]
        and slip_fingerprint(entry.get("slips", [])) == fingerprint
        for entry in slip_history
    ):
        slip_history.append({
            "date": current_slip["date"],
            "updated": now.isoformat(),
            "slips": current_slip["slips"],
        })

# 1. mark past free tips and archived slip picks won or lost
results = load("results.json", [])
pending_slip_picks = [
    pick
    for snapshot in slip_history
    for slip in snapshot.get("slips", [])
    for pick in slip.get("picks", [])
    if pick.get("result") == "pending" and pick.get("id") and pick.get("league")
]
score_leagues = {
    item["league"]
    for item in results
    if item["result"] == "pending"
} | {pick["league"] for pick in pending_slip_picks}
for league in score_leagues:
    try:
        games = {g["id"]: g for g in get(f"{BASE}/{league}/scores/?apiKey={KEY}&daysFrom=3")}
    except OSError:
        continue
    for r in results:
        g = games.get(r["id"])
        if r["result"] == "pending" and g and g["completed"] and g["scores"]:
            goals = {x["name"]: int(x["score"]) for x in g["scores"]}
            h, a = goals[g["home_team"]], goals[g["away_team"]]
            kind = r.get("kind") or ("h" if r["team"] == g["home_team"] else "a")
            r["result"] = "won" if hit(kind, h, a) else "lost"
    for pick in pending_slip_picks:
        if pick["league"] != league:
            continue
        game = games.get(pick["id"])
        if not (game and game["completed"] and game["scores"]):
            continue
        goals = {score["name"]: int(score["score"]) for score in game["scores"]}
        if game["home_team"] not in goals or game["away_team"] not in goals:
            continue
        result = hit(pick["kind"], goals[game["home_team"]], goals[game["away_team"]])
        pick["result"] = "won" if result else "lost"

# 2. rate every market in today's matches
picks, chances = [], []
for league, code in LEAGUES.items():
    if league not in active:
        continue
    # the events list is free, so only pay for odds when there is a game soon
    events = get(f"{BASE}/{league}/events?apiKey={KEY}")
    if not any(now < when(e) < now + timedelta(hours=36) for e in events):
        continue
    records = team_records(code)
    for g in get(f"{BASE}/{league}/odds/?apiKey={KEY}&regions=eu&markets=h2h,totals&oddsFormat=decimal"):
        start = when(g)
        if not now < start < now + timedelta(hours=48):
            continue
        prices = {}
        for b in g["bookmakers"]:
            for m in b["markets"]:
                for o in m["outcomes"]:
                    prices.setdefault((m["key"], o["name"], o.get("point")), []).append(o["price"])
        mid = {k: statistics.median(v) for k, v in prices.items() if len(v) >= 3}
        home, away = g["home_team"], g["away_team"]
        three = [mid.get(("h2h", n, None)) for n in (home, "Draw", away)]
        if not all(three):
            continue
        total = sum(1 / x for x in three)
        ph, pd, pa = [1 / x / total for x in three]
        chances.append({"home": home, "away": away, "start": g["commence_time"],
                        "p": [round(100 * x) for x in (ph, pd, pa)]})
        if str(start.astimezone(EAT).date()) != today:
            continue
        options = [("h", f"{home} to win", three[0], ph, False),
                   ("a", f"{away} to win", three[2], pa, False),
                   ("1x", f"{home} or draw", 0.95 / (ph + pd), ph + pd, True),
                   ("x2", f"{away} or draw", 0.95 / (pa + pd), pa + pd, True)]
        for (market, name, line), over in mid.items():
            other = mid.get(("totals", "Under", line))
            if market == "totals" and name == "Over" and other and line % 1 == 0.5:
                po = (1 / over) / (1 / over + 1 / other)
                options += [(f"o{line}", f"Over {line} goals", over, po, False),
                            (f"u{line}", f"Under {line} goals", other, 1 - po, False)]
        calc = model(records, home, away)
        for kind, label, odds, market_p, estimated in options:
            p = 0.6 * market_p + 0.4 * calc(kind) if calc else market_p
            picks.append({"id": g["id"], "league": league, "kind": kind, "label": label,
                          "odds": odds, "p": p, "approx": estimated, "checked": bool(calc),
                          "match": f"{home} vs {away}", "time": f"{start.astimezone(EAT):%H:%M}"})

# 3. build the free tip and slips
def best(rule, count):
    chosen, used = [], set()
    for x in sorted(picks, key=lambda x: (x["checked"], x["p"]), reverse=True):
        if x["id"] not in used and rule(x):
            chosen.append(x)
            used.add(x["id"])
    return chosen[:count]

def show(x):
    return {"match": f'{x["match"]} ({x["time"]})', "tip": x["label"],
            "odds": ("about " if x["approx"] else "") + f'{x["odds"]:.2f}',
            "chance": round(100 * x["p"]), "id": x["id"], "league": x["league"],
            "kind": x["kind"], "result": "pending"}

slips = []
for name, rule in [("Safer slip", lambda x: x["p"] >= 0.65 and x["odds"] >= 1.2),
                   ("Goals slip", lambda x: x["kind"][0] in "ou" and x["p"] >= 0.55 and x["odds"] >= 1.3),
                   ("Bigger odds (risky)", lambda x: x["p"] >= 0.45 and x["odds"] >= 1.7)]:
    chosen = best(rule, 3)
    if len(chosen) > 1 and [show(x) for x in chosen] not in [s["picks"] for s in slips]:
        slips.append({"name": name, "picks": [show(x) for x in chosen],
                      "total": f'{math.prod(x["odds"] for x in chosen):.2f}',
                      "chance": round(100 * math.prod(x["p"] for x in chosen))})

old = load("tip.json", {})
if not (old.get("date") == today and old.get("odds")):
    top = best(lambda x: x["p"] >= 0.6 and x["odds"] >= 1.25 and not x["approx"], 1)
    if top:
        x = top[0]
        s = show(x)
        save("tip.json", {"date": today, "match": s["match"],
                          "tip": f'{s["tip"]} (est. {s["chance"]}%)', "odds": s["odds"]})
        results.append({"id": x["id"], "league": x["league"], "date": today, "kind": x["kind"],
                        "team": x["label"], "match": x["match"], "odds": s["odds"], "result": "pending"})
    else:
        save("tip.json", {"date": today, "match": "No pick today",
                          "tip": "No match is strong enough.", "odds": ""})

if not slips:
    if current_slip.get("date") == today and current_slip.get("slips"):
        slips = current_slip["slips"]
        print("No new slips qualified; keeping today's previously published slips")
    else:
        today_archives = [entry for entry in slip_history if entry.get("date") == today and entry.get("slips")]
        if today_archives:
            latest = max(today_archives, key=lambda entry: entry.get("updated", ""))
            slips = latest["slips"]
            print("No new slips qualified; restoring today's latest archived slips")

save("slip.json", {"date": today, "slips": slips})
if slips:
    fingerprint = slip_fingerprint(slips)
    if not any(
        entry.get("date") == today
        and slip_fingerprint(entry.get("slips", [])) == fingerprint
        for entry in slip_history
    ):
        slip_history.append({
            "date": today,
            "updated": now.isoformat(),
            "slips": slips,
        })
save("odds.json", chances)
save("results.json", results)
save("slip-history.json", slip_history)
print(len(picks), "options rated,", sum(x["checked"] for x in picks), "checked against team records")
