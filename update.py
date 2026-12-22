#!/usr/bin/env python3
"""Holt abgeschlossene Spieltage von Sleeper und schreibt sie in index.html (const D = {...}).
Hauptrunde (1-14) in D.weeks, Playoffs (15-17) in D.playoffs.
Läuft per GitHub Actions jeden Dienstag früh. Nur Python-Standardbibliothek."""
import json, re, sys, time, datetime, urllib.request

LEAGUE = "1389357715347750912"
SEASON = 2026
REG_WEEKS = 14          # Hauptrunde: Rangpunkte nur Woche 1-14
PO_WEEKS = [15, 16, 17] # Playoffs: 15 Ausscheidung, 16+17 Finale (Summe)
ALL_WEEKS = list(range(1, REG_WEEKS + 1)) + PO_WEEKS
FILE = "index.html"

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "nflgt-portal"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)

def sleeper(path):
    return get("https://api.sleeper.app/v1/" + path)

html = open(FILE, encoding="utf-8").read()
m = re.search(r"const D = (\{.*?\});\n", html, re.S)
if not m:
    sys.exit("const D nicht gefunden")
D = json.loads(m.group(1))
D.setdefault("playoffs", {})
def store(w):
    return D["weeks"] if w <= REG_WEEKS else D["playoffs"]

# Sleeper-Anzeigename -> Teamschlüssel im Portal (über "owner", robust gegen Umbenennungen)
by_owner = {v["owner"]: k for k, v in D["teams"].items()}
users = sleeper(f"league/{LEAGUE}/users")
rosters = sleeper(f"league/{LEAGUE}/rosters")
uname = {u["user_id"]: u["display_name"] for u in users}
team_of = {}
for r in rosters:
    dn = uname.get(r["owner_id"])
    if dn not in by_owner:
        sys.exit(f"Unbekannter Besitzer {dn}: bitte in D.teams eintragen")
    team_of[r["roster_id"]] = by_owner[dn]

# Getradete Draft-Picks der nächsten Saison (für die Liste "Wer hat welche Picks?")
NEXT = SEASON + 1
tp = sleeper(f"league/{LEAGUE}/traded_picks")
picks = {"season": NEXT, "rounds": (D.get("picks") or {}).get("rounds", 14),
         "asof": datetime.datetime.now(datetime.timezone.utc).date().isoformat(),
         "traded": sorted([[t["round"], team_of[t["roster_id"]], team_of[t["owner_id"]]]
                           for t in tp if str(t.get("season")) == str(NEXT)], key=lambda x: (x[1], x[0]))}
old_picks = D.get("picks") or {}
picks_changed = old_picks.get("traded") is None or sorted(map(tuple, old_picks["traded"])) != sorted(map(tuple, picks["traded"]))
if picks_changed:
    D["picks"] = picks
    print("Picks", NEXT, "geändert:", picks["traded"])

# Zeitstempel im Link, damit kein zwischengespeicherter (veralteter) Spielplan kommt
sched = get(f"https://api.sleeper.com/schedule/nfl/regular/{SEASON}?t={int(time.time())}")
today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
def complete(w):
    # Spiel zählt als beendet, wenn Sleeper es so markiert ODER sein (US-)Datum vor dem heutigen UTC-Datum liegt.
    # Wird ein Spieltag zu früh übernommen, rechnet der nächste Lauf die letzte Woche ohnehin neu.
    g = [x for x in sched if x.get("week") == w]
    return bool(g) and all(x.get("status") == "complete" or (x.get("date") or "9999") < today for x in g)
for w in ALL_WEEKS:
    g = [x for x in sched if x.get("week") == w]
    if g and not complete(w):
        print(f"Woche {w} offen:", ", ".join(f"{x.get('away')}@{x.get('home')} {x.get('status')} {x.get('date')}" for x in g if x.get("status") != "complete"))
        break

done = [w for w in ALL_WEEKS if complete(w)]
have = sorted([int(k) for k in D["weeks"]] + [int(k) for k in D["playoffs"]])
todo = [w for w in done if str(w) not in store(w)]
if have and have[-1] in done:
    todo = sorted(set(todo + [have[-1]]))      # letzte Woche erneut (Stat-Korrekturen)
print("abgeschlossen:", done, "| vorhanden:", have, "| berechne:", todo)
# Playoffs: Vorschau auf den nächsten offenen Playoff-Spieltag (Aufstellungen, Prognosen, Verletzungen)
next_po = next((w for w in PO_WEEKS if not complete(w)), None)
need_preview = next_po is not None and len(D["weeks"]) >= REG_WEEKS
if not todo and D.get("live") is None and not picks_changed and not need_preview and D.get("preview") is None:
    print("nichts zu tun"); sys.exit(0)

players = get("https://api.sleeper.app/v1/players/nfl") if (todo or need_preview) else {}
def pos(pid):
    p = players.get(pid)
    if p and p.get("position"):
        return p["position"]
    return "DEF" if not pid.isdigit() else "?"

for w in todo:
    mt = sleeper(f"league/{LEAGUE}/matchups/{w}")
    pr = get(f"https://api.sleeper.com/projections/nfl/{SEASON}/{w}?season_type=regular"
             "&position[]=QB&position[]=RB&position[]=WR&position[]=TE&position[]=DEF")
    proj = {p["player_id"]: (p.get("stats") or {}).get("pts_half_ppr") or 0 for p in pr}
    old = {r["team"]: r for r in store(w).get(str(w), [])}
    rows = []
    for x in mt:
        pp = x.get("players_points") or {}
        used, opt = set(), 0.0
        for position, n in (("QB", 1), ("RB", 2), ("WR", 2), ("TE", 1), ("DEF", 1)):
            cand = sorted(((pp.get(i, 0), i) for i in x["players"] if pos(i) == position), reverse=True)[:n]
            for v, i in cand:
                used.add(i); opt += v
        flex = sorted((pp.get(i, 0) for i in x["players"] if pos(i) in ("RB", "WR", "TE") and i not in used), reverse=True)[:2]
        opt += sum(flex)
        team = team_of[x["roster_id"]]
        projected = old[team]["proj"] if team in old else round(sum(proj.get(i, 0) for i in x["starters"]), 2)
        rows.append({"team": team, "pts": round(x["points"], 2), "proj": projected,
                     "opt": round(opt, 2), "bench": round(sum(pp.values()) - x["points"], 2)})
    store(w)[str(w)] = rows
    print(f"Woche {w}:", ", ".join(f"{r['team']} {r['pts']}" for r in sorted(rows, key=lambda r: -r["pts"])))

def seeds14():
    acc = {t: [0, 0.0] for t in D["teams"]}
    for w in range(1, REG_WEEKS + 1):
        for i, r in enumerate(sorted(D["weeks"][str(w)], key=lambda r: -r["pts"])):
            acc[r["team"]][0] += len(acc) - 1 - i; acc[r["team"]][1] += r["pts"]
    return sorted(acc, key=lambda t: (-acc[t][0], -acc[t][1]))

def build_preview(week, alive):
    rp = get(f"https://api.sleeper.com/projections/nfl/{SEASON}/{week}?season_type=regular"
             "&position[]=QB&position[]=RB&position[]=WR&position[]=TE&position[]=DEF")
    proj = {p["player_id"]: round((p.get("stats") or {}).get("pts_half_ppr") or 0, 1) for p in rp}
    games = [g for g in sched if g.get("week") == week]
    opp = {}
    for g in games:
        opp[g["home"]] = "vs " + g["away"]; opp[g["away"]] = "@ " + g["home"]
    slots = ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "FLEX", "DEF"]
    nm = lambda pid: (players.get(pid, {}).get("first_name", "")[:1] + ". " + players.get(pid, {}).get("last_name", "")) if pid.isdigit() else pid + " D/ST"
    out = {"week": week, "asof": datetime.datetime.now(datetime.timezone.utc).strftime("%d.%m.%Y"), "teams": {}, "games": []}
    count = {}
    for r in sleeper(f"league/{LEAGUE}/rosters"):
        t = team_of[r["roster_id"]]
        if t not in alive:
            continue
        st = r.get("starters") or []
        rows, tot = [], 0
        for i, pid in enumerate(st):
            p = players.get(pid, {}); nfl = p.get("team") or ("" if pid.isdigit() else pid)
            pj = proj.get(pid, 0); tot += pj
            rows.append([slots[i] if i < len(slots) else "BN", "– leer –" if pid == "0" else nm(pid), p.get("position") or "DEF", nfl,
                         opp.get(nfl, "spielfrei"), pj, p.get("injury_status") or ""])
            if nfl in opp:
                count[nfl] = count.get(nfl, 0) + 1
        bench = sorted([[nm(pid), players.get(pid, {}).get("position") or "DEF", proj.get(pid, 0), players.get(pid, {}).get("injury_status") or ""]
                        for pid in (r.get("players") or []) if pid not in st], key=lambda x: -x[2])[:3]
        out["teams"][t] = {"proj": round(tot, 1), "rows": rows, "bench": bench}
    for g in games:
        out["games"].append([g["away"], g["home"], g.get("date"), count.get(g["home"], 0) + count.get(g["away"], 0)])
    out["games"].sort(key=lambda x: (-x[3], x[2] or ""))
    return out

if need_preview:
    sd = seeds14()
    if next_po == 15:
        alive = sd[:6]
    else:
        mid = sd[2:6]
        p15 = {r["team"]: r["pts"] for r in D["playoffs"].get("15", [])}
        alive = sd[:2] + sorted(mid, key=lambda t: -p15.get(t, 0))[:2]
    pv = build_preview(next_po, alive)
    old = D.get("preview") or {}
    if {k: v for k, v in old.items() if k != "asof"} != {k: v for k, v in pv.items() if k != "asof"}:
        D["preview"] = pv
        print("Vorschau Spieltag", next_po, ":", {t: x["proj"] for t, x in pv["teams"].items()})
elif D.get("preview") is not None:
    D["preview"] = None

def build_finproj(alive):
    """Beste mögliche Aufstellung der Finalisten für Spieltag 16 und 17 (Grundlage der Titelchancen)."""
    out = {t: {} for t in alive}
    for week in (16, 17):
        rp = get(f"https://api.sleeper.com/projections/nfl/{SEASON}/{week}?season_type=regular"
                 "&position[]=QB&position[]=RB&position[]=WR&position[]=TE&position[]=DEF")
        proj = {p["player_id"]: (p.get("stats") or {}).get("pts_half_ppr") or 0 for p in rp}
        opp = {}
        for g in sched:
            if g.get("week") == week:
                opp[g["home"]] = "vs " + g["away"]; opp[g["away"]] = "@ " + g["home"]
        for r in sleeper(f"league/{LEAGUE}/rosters"):
            t = team_of[r["roster_id"]]
            if t not in alive:
                continue
            cand = []
            for pid in r.get("players") or []:
                p = players.get(pid, {}); d = not pid.isdigit(); nfl = pid if d else p.get("team")
                inj = "" if d else (p.get("injury_status") or "")
                pj = 0 if nfl not in opp or inj in ("Out", "IR", "Sus", "PUP") else round(proj.get(pid, 0), 1)
                cand.append({"id": pid, "n": pid + " D" if d else p.get("full_name", pid), "p": "DEF" if d else p.get("position"), "t": nfl, "pj": pj, "i": inj})
            used, rows, q = set(), [], []
            for s in ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "FLEX", "DEF"]:
                ok = [c for c in cand if c["id"] not in used and (c["p"] in ("RB", "WR", "TE") if s == "FLEX" else c["p"] == s)]
                if ok:
                    b = max(ok, key=lambda c: c["pj"]); used.add(b["id"])
                    rows.append([s, b["n"], b["p"], b["t"], opp.get(b["t"], "spielfrei"), b["pj"], b["i"], ""])
            for s, n, pos, _, _, pj, inj, _ in rows:
                if inj == "Questionable":
                    ok = [c for c in cand if c["id"] not in used and (c["p"] == pos or (s in ("RB", "WR", "FLEX") and c["p"] in ("RB", "WR", "TE")))]
                    b = max(ok, key=lambda c: c["pj"], default=None)
                    if b: used.add(b["id"])
                    q.append([n, pj, b["n"] if b else "", b["pj"] if b else 0])
            out[t][str(week)] = {"proj": round(sum(x[5] for x in rows), 1), "rows": rows, "q": q}
    return {"asof": datetime.datetime.now(datetime.timezone.utc).strftime("%d.%m.%Y"), "teams": out}

if need_preview and next_po in (16, 17):
    try:
        fp = build_finproj(list(D["preview"]["teams"]))
        if fp["teams"] != (D.get("finproj") or {}).get("teams"):
            D["finproj"] = fp
            print("Titelchancen: neue Prognosen", {t: (x["16"]["proj"], x["17"]["proj"]) for t, x in fp["teams"].items()})
    except Exception as e:
        print("Titelchancen unverändert:", e)

D["live"] = None
new = html[:m.start(1)] + json.dumps(D, ensure_ascii=False) + html[m.end(1):]
if new != html:
    open(FILE, "w", encoding="utf-8").write(new)
    print("index.html aktualisiert")
else:
    print("keine Änderung")
