import datetime as dt, html, json, math, os, time, urllib.error, urllib.request
from zoneinfo import ZoneInfo

LEAGUES = [("Висша лига", ["premierleague"], ("EN", "GB")),
           ("Ла Лига", ["laliga", "primeradivision"], ("ES",)),
           ("Серия А", ["seriea"], ("IT",)),
           ("Бундеслига", ["bundesliga"], ("GE", "DE")),
           ("Лига 1", ["ligue1"], ("FR",)),
           ("Шампионска лига", ["championsleague", "uefachampionsleague"], ())]
CL = "Шампионска лига"
SEASONS = ["2025/2026", "2026/2027"]
KEYS = {"sot": "ShotsOnTarget", "corners": "corners", "yellow": "yellow_cards",
        "red": "red_cards", "xg": "expected_goals"}
PERIODS = [("All", "Цял мач"), ("FirstHalf", "1-во полувреме"), ("SecondHalf", "2-ро полувреме")]
# (ключ, име, ((за отбор: цял мач), (за отбор: полувреме)), ((общо: цял мач), (общо: полувреме)))
MARKETS = [("g", "Голове", ([0.5, 1.5, 2.5], [0.5, 1.5]), ([1.5, 2.5, 3.5], [0.5, 1.5])),
           ("corners", "Корнери", ([2.5, 3.5, 4.5, 5.5, 6.5], [0.5, 1.5, 2.5, 3.5]), ([8.5, 9.5, 10.5], [3.5, 4.5, 5.5])),
           ("sot", "Точни удари", ([2.5, 3.5, 4.5, 5.5], [0.5, 1.5, 2.5]), ([7.5, 8.5, 9.5], [3.5, 4.5])),
           ("yellow", "Жълти картони", ([0.5, 1.5, 2.5], [0.5, 1.5]), ([2.5, 3.5, 4.5], [0.5, 1.5, 2.5])),
           ("red", "Червени картони", ([0.5], [0.5]), ([0.5], [0.5]))]

def get(path):
    req = urllib.request.Request("https://api.pitchapi.dev/v1" + path,
                                 headers={"X-API-KEY": os.environ["KEY"], "User-Agent": "football-stats"})
    for attempt in range(4):
        try:
            time.sleep(0.12)
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)["data"]
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise SystemExit(f"{path}: {e.code} {e.read().decode()}")
            if e.code == 404:
                return None
        except (urllib.error.URLError, TimeoutError):
            pass
        time.sleep(5 * (attempt + 1))
    print("Неуспешна заявка:", path)
    return None


def num(v):
    try:
        return float(str(v).split()[0])
    except (ValueError, IndexError):
        return None


def parse(m, stats, events):
    """Един мач -> {период: {показател: [домакин, гост]}}"""
    out = {}
    for p in stats["periods"]:
        found = {i["key"]: i for g in p["groups"] for i in g["items"]}
        out[p["period"]] = {k: [num(found[a]["home"]), num(found[a]["away"])]
                            for k, a in KEYS.items() if a in found}
        out[p["period"]].setdefault("red", [0, 0])
    goals = [e for e in events["events"] if e["event_type"] == "goal"]
    final = [m["score_home"], m["score_away"]]
    for flip_own in (False, True):
        half = {"FirstHalf": [0, 0], "SecondHalf": [0, 0]}
        for e in goals:
            if e["period"] in half:
                side = 0 if e["team_id"] == m["home_team"]["id"] else 1
                if flip_own and e.get("is_own_goal"):
                    side = 1 - side
                half[e["period"]][side] += 1
        if [half["FirstHalf"][i] + half["SecondHalf"][i] for i in (0, 1)] == final:
            for name, value in half.items():
                out.setdefault(name, {})["g"] = value
            break
    out.setdefault("All", {})["g"] = final
    return out


def history(team, matches):
    """Последните 15 мача в първенството (или в ШЛ, ако първенството не се следи)."""
    mine = [m for m in matches if team in (m["h"], m["a"])]
    domestic = [m for m in mine if m["league"] != CL]
    return sorted(domestic or mine, key=lambda m: m["time"], reverse=True)[:15]


def strength(team, games, avg):
    scored = conceded = total = 0
    for i, m in enumerate(games):
        side = 0 if m["h"] == team else 1
        all_ = m["s"]["All"]
        goals = all_["g"]
        xg = all_.get("xg") or goals
        xg = [goals[k] if xg[k] is None else xg[k] for k in (0, 1)]
        w = 0.95 ** i
        scored += w * (goals[side] + xg[side]) / 2
        conceded += w * (goals[1 - side] + xg[1 - side]) / 2
        total += w
    if not total:
        return 1, 1
    trust = len(games) / (len(games) + 5)
    return (1 + trust * (scored / total / avg - 1), 1 + trust * (conceded / total / avg - 1))


def predict(lh, la):
    pois = lambda l, k: math.exp(-l) * l ** k / math.factorial(k)
    grid = {(i, j): pois(lh, i) * pois(la, j) for i in range(11) for j in range(11)}
    norm = sum(grid.values())
    prob = lambda f: round(100 * sum(p for (i, j), p in grid.items() if f(i, j)) / norm)
    return {"1": prob(lambda i, j: i > j), "X": prob(lambda i, j: i == j), "2": prob(lambda i, j: i < j),
            "o15": prob(lambda i, j: i + j > 1), "o25": prob(lambda i, j: i + j > 2),
            "btts": prob(lambda i, j: i > 0 and j > 0)}


def pairs(games, team, period, key):
    """(за отбора, против него) за всеки мач с данни"""
    out = []
    for m in games:
        v = m["s"].get(period, {}).get(key)
        if v and None not in v:
            side = 0 if m["h"] == team else 1
            out.append((v[side], v[1 - side]))
    return out


def hits(values, line):
    if not values:
        return "–"
    n = sum(v > line for v in values)
    return f"{n}/{len(values)} <small>{round(100 * n / len(values))}%</small>"


def mean_of(values):
    return f"{sum(values) / len(values):.2f}" if values else "–"


def compare(teams, title):
    """teams: [(id, име, мачове), (id, име, мачове)]"""
    head = "".join(f"<th>{html.escape(name)}</th>" for _, name, _ in teams)
    row = lambda label, values: f"<tr><td>{label}</td>" + "".join(f"<td>{v}</td>" for v in values) + "</tr>"
    out = f"<details><summary>{title}</summary>"
    for period, period_name in PERIODS:
        out += f"<details><summary>{period_name}</summary>"
        for key, market, own_lines, total_lines in MARKETS:
            data = [pairs(games, team, period, key) for team, _, games in teams]
            own = [[p[0] for p in d] for d in data]
            against = [[p[1] for p in d] for d in data]
            total = [[p[0] + p[1] for p in d] for d in data]
            half = 0 if period == "All" else 1
            line_name = lambda x: "над " + str(x).replace(".", ",")
            out += f"<h4>{market}</h4><table><tr><th></th>{head}</tr>"
            out += row("Средно за отбора", [mean_of(v) for v in own])
            out += row("Средно против", [mean_of(v) for v in against])
            out += row("Средно общо", [mean_of(v) for v in total])
            out += "<tr class=sub><td colspan=3>Само за отбора</td></tr>"
            for x in own_lines[half]:
                out += row(line_name(x), [hits(v, x) for v in own])
            out += "<tr class=sub><td colspan=3>Общо в мача</td></tr>"
            for x in total_lines[half]:
                out += row(line_name(x), [hits(v, x) for v in total])
            out += "</table>"
        out += "</details>"
    return out + "</details>"


STYLE = """:root{color-scheme:light dark;--bg:#f3f6f4;--card:#fff;--ink:#10231a;--mute:#5d7066;--h:#14734a;--d:#c9d3cd;--a:#23466e}
@media(prefers-color-scheme:dark){:root{--bg:#0e1b15;--card:#172920;--ink:#e9f2ec;--mute:#9db2a6;--h:#3fbd82;--d:#43594d;--a:#6c9bd2}}
body{margin:0;padding:16px;background:var(--bg);color:var(--ink);font:16px/1.45 'Sofia Sans',system-ui,sans-serif}
main{max-width:640px;margin:auto}h2{margin:28px 0 8px}article{background:var(--card);border-radius:12px;padding:14px;margin:10px 0}
h3{margin:0;font-size:18px}small,.avg,th{color:var(--mute)}.bar{display:flex;height:10px;margin:10px 0 4px;gap:2px}
summary{cursor:pointer;padding:10px 0;color:var(--h)}table{width:100%;border-collapse:collapse;font-size:14px}
td,th{padding:5px 2px;border-bottom:1px solid var(--d);text-align:right}td:first-child{text-align:left}.sub td{font-weight:700;padding-top:12px}details details{padding-left:4px}"""


def main():
    try:
        db = json.load(open("data.json"))
    except FileNotFoundError:
        db = {"matches": {}, "log": {}}
    catalogue = get("/leagues")["leagues"]
    now = dt.datetime.now(dt.timezone.utc)
    finished, upcoming = [], []
    for label, names, codes in LEAGUES:
        ids = [l["id"] for l in catalogue
               if l["name"].lower().replace(" ", "") in names
               and (not codes or str(l.get("country_code")).upper().startswith(codes))]
        if not ids:
            print("Не е намерена лига:", label)
            continue
        for season in SEASONS:
            data = get(f"/leagues/{ids[0]}/matches?season={season}&status=all")
            for m in (data or {}).get("matches", []):
                start = dt.datetime.fromisoformat(m["time_utc"].replace("Z", "+00:00"))
                item = {"raw": m, "league": label, "time": m["time_utc"],
                        "h": m["home_team"]["id"], "a": m["away_team"]["id"]}
                if m["status"] == "finished" and m["score_home"] is not None:
                    finished.append(item)
                elif m["status"] == "not_started" and now < start < now + dt.timedelta(days=15):
                    upcoming.append(item)

    teams = {t for f in upcoming for t in (f["h"], f["a"])}
    needed = {m["raw"]["id"]: m for t in teams for m in history(t, finished)}
    print(f"Предстоящи: {len(upcoming)}, нужни мачове: {len(needed)}")
    for mid, m in needed.items():
        if mid not in db["matches"]:
            stats, events = get(f"/matches/{mid}/stats"), get(f"/matches/{mid}/events")
            if stats and events:
                db["matches"][mid] = {k: m[k] for k in ("league", "time", "h", "a")}
                db["matches"][mid]["s"] = parse(m["raw"], stats, events)

    stored = list(db["matches"].values())
    sofia = ZoneInfo("Europe/Sofia")
    body, current = "", None
    order = [l[0] for l in LEAGUES]
    for f in sorted(upcoming, key=lambda f: (order.index(f["league"]), f["time"])):
        m = f["raw"]
        pool = [x for x in stored if x["league"] == f["league"]] or stored
        if not pool:
            continue
        home_avg = max(0.5, sum(x["s"]["All"]["g"][0] for x in pool) / len(pool))
        away_avg = max(0.5, sum(x["s"]["All"]["g"][1] for x in pool) / len(pool))
        gh, ga = history(f["h"], stored), history(f["a"], stored)
        mean = (home_avg + away_avg) / 2
        (ah, dh), (aa, da) = strength(f["h"], gh, mean), strength(f["a"], ga, mean)
        p = predict(home_avg * ah * da, away_avg * aa * dh)
        if gh and ga:
            db["log"][m["id"]] = p
        if f["league"] != current:
            current = f["league"]
            body += f"<h2>{current}</h2>"
        when = dt.datetime.fromisoformat(f["time"].replace("Z", "+00:00")).astimezone(sofia)
        hn, an = m["home_team"]["name"], m["away_team"]["name"]
        body += (f"<article><h3>{html.escape(hn)} – {html.escape(an)}</h3><small>{when:%d.%m, %H:%M}</small>"
                 f"<div class=bar><i style='flex:{p['1']};background:var(--h)'></i><i style='flex:{p['X']};background:var(--d)'></i>"
                 f"<i style='flex:{p['2']};background:var(--a)'></i></div>"
                 f"<div>1: <b>{p['1']}%</b> &nbsp; X: <b>{p['X']}%</b> &nbsp; 2: <b>{p['2']}%</b></div>"
                 f"<div>Над 1,5: {p['o15']}% &nbsp; Над 2,5: {p['o25']}% &nbsp; Гол/гол: {p['btts']}%</div>"
                 + compare([(f["h"], hn, gh), (f["a"], an, ga)], f"Статистика: последни {max(len(gh), len(ga))} мача")
                 + compare([(f["h"], hn, [x for x in gh if x["h"] == f["h"]]), (f["a"], an, [x for x in ga if x["a"] == f["a"]])],
                           "Домакинът у дома, гостът навън") + "</article>")

    done = hit = 0
    for f in finished:
        p = db["log"].get(f["raw"]["id"])
        if p:
            h, a = f["raw"]["score_home"], f["raw"]["score_away"]
            done += 1
            hit += max("1X2", key=p.get) == ("1" if h > a else "2" if a > h else "X")
    record = f"Познати изходи: {hit} от {done}." if done else "Точността ще се появи след първите изиграни мачове."

    os.makedirs("site", exist_ok=True)
    with open("site/index.html", "w", encoding="utf-8") as out:
        out.write("<!doctype html><html lang=bg><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                  "<title>Футболни прогнози</title><link href='https://fonts.googleapis.com/css2?family=Sofia+Sans:wght@400;700&display=swap' rel=stylesheet>"
                  f"<style>{STYLE}</style><main><h1>Футболни прогнози</h1>"
                  f"<small>Обновено {now.astimezone(sofia):%d.%m.%Y, %H:%M}. {record} Прогнозите са вероятности, не сигурни резултати. "
                  "В Шампионската лига сравнението между различни първенства е по-неточно.</small>"
                  f"{body or '<p>Няма мачове в следващите 15 дни.</p>'}</main></html>")
    json.dump(db, open("data.json", "w"), separators=(",", ":"))


if __name__ == "__main__":
    main()
