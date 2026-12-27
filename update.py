import datetime as dt, difflib, html, json, math, os, time, unicodedata, urllib.error, urllib.request
from zoneinfo import ZoneInfo

LEAGUES = [("Висша лига", ["premierleague"], ("EN", "GB")),
           ("Чемпиъншип", ["championship", "eflchampionship"], ("EN", "GB")),
           ("Ла Лига", ["laliga", "primeradivision"], ("ES",)),
           ("Серия А", ["seriea"], ("IT",)),
           ("Бундеслига", ["bundesliga"], ("GE", "DE")),
           ("Лига 1", ["ligue1"], ("FR",)),
           ("Португалска лига", ["ligaportugal", "primeiraliga", "ligaportugalbetclic", "ligaportugal1"], ("PO", "PT", "PR")),
           ("Шампионска лига", ["championsleague", "uefachampionsleague"], ()),
           ("Лига Европа", ["europaleague", "uefaeuropaleague"], ()),
           ("Лига на конференциите", ["conferenceleague", "europaconferenceleague", "uefaconferenceleague",
                                      "uefaeuropaconferenceleague"], ())]
CL = "Шампионска лига"
CUPS = (CL, "Лига Европа", "Лига на конференциите")
TOP5 = ("Висша лига", "Ла Лига", "Серия А", "Бундеслига", "Лига 1")  # само за тях има коефициенти
SEASONS = ["2025/2026", "2026/2027"]
KEYS = {"sot": "ShotsOnTarget", "corners": "corners", "yellow": "yellow_cards",
        "red": "red_cards", "xg": "expected_goals",
        "shots": "total_shots", "fouls": "fouls", "offsides": "Offsides", "saves": "keeper_saves"}
PERIODS = [("All", "Цял мач"), ("FirstHalf", "1-во полувреме"), ("SecondHalf", "2-ро полувреме")]
# (ключ, име, ((за отбор: цял мач), (за отбор: полувреме)), ((общо: цял мач), (общо: полувреме)))
MARKETS = [("g", "Голове", ([0.5, 1.5, 2.5], [0.5, 1.5]), ([1.5, 2.5, 3.5], [0.5, 1.5])),
           ("corners", "Корнери", ([2.5, 3.5, 4.5, 5.5, 6.5], [0.5, 1.5, 2.5, 3.5]), ([8.5, 9.5, 10.5], [3.5, 4.5, 5.5])),
           ("sot", "Точни удари", ([2.5, 3.5, 4.5, 5.5], [0.5, 1.5, 2.5]), ([7.5, 8.5, 9.5], [3.5, 4.5])),
           ("yellow", "Жълти картони", ([0.5, 1.5, 2.5], [0.5, 1.5]), ([2.5, 3.5, 4.5], [0.5, 1.5, 2.5])),
           ("red", "Червени картони", ([0.5], [0.5]), ([0.5], [0.5])),
           ("shots", "Удари", ([8.5, 10.5, 12.5, 14.5], [3.5, 5.5]), ([20.5, 23.5, 26.5], [9.5, 11.5])),
           ("fouls", "Фалове", ([8.5, 10.5, 12.5], [4.5, 5.5]), ([20.5, 23.5, 26.5], [9.5, 11.5])),
           ("offsides", "Засади", ([0.5, 1.5, 2.5], [0.5, 1.5]), ([2.5, 3.5, 4.5], [0.5, 1.5])),
           ("saves", "Спасявания", ([1.5, 2.5, 3.5], [0.5, 1.5]), ([4.5, 5.5, 6.5], [1.5, 2.5]))]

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


def players(mid, names):
    """Стартови състави и принос (xG + xA) на играчите в един изигран мач."""
    lu, pl = get(f"/matches/{mid}/lineups"), get(f"/matches/{mid}/players")
    out = {}
    if not lu or not pl:
        return out
    for side, key in (("h", "home"), ("a", "away")):
        team = lu[key + "_team"]["id"]
        starters = (lu.get(key) or {}).get("starters") or []
        names.update({x["player_id"]: x["name"] for x in starters})
        value, tally = {}, {}
        for x in pl:
            if x["team_id"] == team:
                found = {v["key"]: v["stat"].get("value") for g in x["stats"] for v in g["stats"].values()}
                c = found.get("xg_and_xa", found.get("expected_goals")) or 0
                tally[x["player"]["id"]] = [found.get(k) or 0 for k in ("goals", "total_shots", "ShotsOnTarget", "assists")]
                names[x["player"]["id"]] = x["player"].get("name", "?")
                if c:
                    value[x["player"]["id"]] = round(c, 2)
        out[side] = {"xi": [x["player_id"] for x in starters], "c": value, "s": tally}
    return out


def lineup_factor(team, games, xi, names):
    """Колко атакуваща сила има днешният състав спрямо обичайния."""
    past = []
    for m in games:
        side = "h" if m["h"] == team else "a"
        if m.get("p", {}).get(side, {}).get("xi"):
            past.append(m["p"][side])
    if len(past) < 5 or not xi:
        return 1, []
    total = {}
    for x in past:
        for player, c in x["c"].items():
            total[player] = total.get(player, 0) + c / len(past)
    worth = lambda ids: sum(total.get(i, 0) for i in ids)
    usual = sum(worth(x["xi"]) for x in past) / len(past)
    regular = [i for i in total if sum(i in x["xi"] for x in past) >= 0.6 * len(past) and i not in xi]
    missing = [names.get(i, "?") for i in sorted(regular, key=total.get, reverse=True)[:4]]
    if not usual:
        return 1, missing
    return min(1.15, max(0.8, 1 + 0.5 * (worth(xi) / usual - 1))), missing


def extras(f, gh, ga, finished, db):
    """Съдия (жълти картони) и директни двубои."""
    stored = db["matches"]
    ref = (get(f"/matches/{f['raw']['id']}") or {}).get("referee")
    cards = lambda ms: [sum(v) for m in ms if (v := m["s"].get("All", {}).get("yellow")) and None not in v]
    mean = lambda v: sum(v) / len(v) if v else 0
    teams = [mean(cards(g)) for g in (gh, ga)]
    out = ""
    if all(teams):
        expected = mean(teams)
        league = mean(cards(m for m in stored.values() if m["league"] == f["league"]))
        judged = cards(m for m in stored.values() if ref and m.get("ref") == ref)
        if judged and league:
            expected *= 1 + len(judged) / (len(judged) + 5) * (mean(judged) / league - 1)
            out += (f"<p>Съдия: {html.escape(ref)}, средно {mean(judged):.1f} жълти в {len(judged)} мача "
                    f"(лигата: {league:.1f})</p>")
        else:
            out += f"<p>Съдия: {html.escape(ref) if ref else 'още не е обявен'} (няма данни за картоните му)</p>"
        out += f"<p>Очаквани жълти картони: <b>{expected:.1f}</b></p>"
    rows = ""
    for m in meetings(f, finished):
        r, st = m["raw"], stored.get(m["raw"]["id"], {}).get("s", {}).get("All", {})
        more = "".join(f", {name} {int(sum(st[k]))}" for k, name in (("corners", "корнери"), ("yellow", "жълти"))
                       if st.get(k) and None not in st[k])
        rows += (f"<tr><td>{m['time'][8:10]}.{m['time'][5:7]}.{m['time'][:4]} {html.escape(r['home_team']['name'])} – "
                 f"{html.escape(r['away_team']['name'])}</td><td><b>{r['score_home']}:{r['score_away']}</b><small>{more}</small></td></tr>")
    return out + f"<details><summary>Директни двубои</summary><table>{rows or '<tr><td>Няма за последните два сезона.</td></tr>'}</table></details>"


def meetings(f, finished):
    both = {f["h"], f["a"]}
    return sorted((m for m in finished if {m["h"], m["a"]} == both), key=lambda m: m["time"], reverse=True)[:4]


def overview(f, hn, an, gh, ga, finished):
    """Място, последни 5 резултата и изход на полувремето."""
    season = [m for m in finished if m["league"] == f["league"] and m["time"] >= "2026-07-01"]
    table = {}
    for m in season:
        x, y = m["raw"]["score_home"], m["raw"]["score_away"]
        for team, a, b in ((m["h"], x, y), (m["a"], y, x)):
            row = table.setdefault(team, [0, 0, 0])
            row[0] += 3 if a > b else 1 if a == b else 0
            row[1] += a - b
            row[2] += a
    order = sorted(table, key=table.get, reverse=True)
    out, half = "", ""
    for team, name, games in ((f["h"], hn, gh), (f["a"], an, ga)):
        mine = sorted((m for m in finished if team in (m["h"], m["a"]) and m["league"] not in CUPS),
                      key=lambda m: m["time"], reverse=True)[:5]
        marks = ""
        for m in reversed(mine):
            a, b = m["raw"]["score_home"], m["raw"]["score_away"]
            if m["a"] == team:
                a, b = b, a
            letter, cls = ("П", "w") if a > b else ("Р", "d") if a == b else ("З", "l")
            marks += f"<u class={cls}>{letter}</u>"
        place = f"{order.index(team) + 1}. място, {table[team][0]} т." if f["league"] not in CUPS and team in table else ""
        out += f"<div class=form><span>{html.escape(name)}<small> {place}</small></span><span>{marks}</span></div>"
        lead = draw = behind = held = 0
        for m in games:
            v, end = m["s"].get("FirstHalf", {}).get("g"), m["s"]["All"]["g"]
            if not v:
                continue
            i = 0 if m["h"] == team else 1
            if v[i] > v[1 - i]:
                lead += 1
                held += end[i] > end[1 - i]
            elif v[i] == v[1 - i]:
                draw += 1
            else:
                behind += 1
        half += (f"<tr><td>{html.escape(name)}</td><td>{lead}</td><td>{draw}</td><td>{behind}</td>"
                 f"<td>{held}/{lead}</td></tr>")
    half = ("<p><b>Резултат на полувремето</b></p><table><tr><th></th><th>води</th><th>равен</th><th>губи</th>"
            f"<th>задържа победа</th></tr>{half}</table>")
    return out, half


def squad(f, hn, an, gh, ga, names):
    out = ""
    for team, name, games in ((f["h"], hn, gh), (f["a"], an, ga)):
        total = {}
        for m in games:
            side = m.get("p", {}).get("h" if m["h"] == team else "a", {})
            for i, v in side.get("s", {}).items():
                t = total.setdefault(i, [0, 0, 0, 0, 0, 0])
                t[0] += 1
                for k in range(4):
                    t[k + 1] += v[k]
                t[5] += m.get("cards", []).count(i)
        rows = "".join(f"<tr><td>{html.escape(names.get(i, '?'))}</td>" + "".join(f"<td>{v:g}</td>" for v in t) + "</tr>"
                       for i, t in sorted(total.items(), key=lambda x: (x[1][1], x[1][3], x[1][2]), reverse=True)[:7])
        out += (f"<p><b>{html.escape(name)}</b></p><table class=pl><tr><th></th><th>М</th><th>Гол</th><th>Уд</th>"
                f"<th>Точ</th><th>Ас</th><th>ЖК</th></tr>{rows}</table>")
    return out


def panel(match, title, content):
    return f"<details class=p name=m{match}><summary>{title}</summary>{content}</details>"


def history(team, matches):
    """Последните 15 мача в първенството (или в ШЛ, ако първенството не се следи)."""
    mine = [m for m in matches if team in (m["h"], m["a"])]
    domestic = [m for m in mine if m["league"] not in CUPS]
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
            wide = lambda label, values: f"<tr><td>{label}</td>" + "".join(f"<td colspan=2>{v}</td>" for v in values) + "</tr>"
            def both(values, line):
                if not values:
                    return "<td>–</td><td>–</td>"
                n = sum(v > line for v in values)
                return f"<td><b>{n}</b><small>/{len(values)}</small></td><td>{len(values) - n}<small>/{len(values)}</small></td>"
            out += f"<details class=m><summary>{market}</summary><table><tr><th></th>"
            out += "".join(f"<th colspan=2>{html.escape(name)}</th>" for _, name, _ in teams) + "</tr>"
            out += wide("Средно за", [mean_of(v) for v in own]) + wide("Средно против", [mean_of(v) for v in against])
            out += wide("Средно общо", [mean_of(v) for v in total])
            for heading, groups, lines in (("Само отборът", own, own_lines[half]), ("Общо в мача", total, total_lines[half])):
                out += f"<tr class=sub><td>{heading}</td>" + "<th>над</th><th>под</th>" * 2 + "</tr>"
                for x in lines:
                    out += f"<tr><td>{str(x).replace('.', ',')}</td>" + "".join(both(v, x) for v in groups) + "</tr>"
            out += "</table></details>"
        out += "</details>"
    return out + "</details>"


def strong(teams):
    """Всички пазари с поне 80% в последните мачове (минимум 8 мача с данни)."""
    found = []
    for team, name, games in teams:
        for period, period_name in PERIODS:
            half = 0 if period == "All" else 1
            for key, market, own_lines, total_lines in MARKETS:
                data = pairs(games, team, period, key)
                for scope, values, lines in ((f"{name} (само отборът)", [a for a, _ in data], own_lines[half]),
                                             (f"общо в мачовете на {name}", [a + b for a, b in data], total_lines[half])):
                    for x in lines:
                        n = sum(v > x for v in values)
                        if len(values) >= 8 and n / len(values) >= 0.8:
                            label = f"{market} над {str(x).replace('.', ',')}, {period_name.lower()}<br><small>{html.escape(scope)}</small>"
                            found.append((n / len(values), f"<tr><td>{label}</td><td>{n}/{len(values)} <b>{round(100 * n / len(values))}%</b></td></tr>"))
    found.sort(key=lambda f: -f[0])
    rows = "".join(r for _, r in found[:15]) or "<tr><td>Няма такива.</td></tr>"
    return f"<details><summary>Над 80% ({len(found)} пазара, най-силните 15)</summary><table>{rows}</table></details>"


STYLE = """:root{color-scheme:dark;--bg:#07170f;--card:#0d2619;--ink:#eef6f1;--mute:#9db2a6;--h:#19d47e;--d:#1f4a33;--a:#6c9bd2}
body{margin:0;padding:16px;background:var(--bg);color:var(--ink);font:16px/1.45 'Sofia Sans',system-ui,sans-serif}
main{max-width:640px;margin:auto}h2{margin:28px 0 8px}article{background:var(--card);border-radius:12px;padding:14px;margin:10px 0}
h3{margin:0;font-size:18px}small,.avg,th{color:var(--mute)}.bar{display:flex;height:10px;margin:10px 0 4px;gap:2px}
main:has(section:target) .home{display:none}.back{color:var(--h)}
nav a{display:flex;align-items:center;gap:10px;background:var(--card);border:1px solid var(--d);color:var(--ink);padding:14px 10px;border-radius:16px;text-decoration:none;line-height:1.2}
nav a span{flex:1}nav a small{display:block;font-size:13px}nav em{color:var(--h);font-size:28px;font-style:normal}
nav i{flex:none;width:40px;height:32px;border-radius:7px;font-style:normal;font-size:28px;text-align:center;line-height:32px}
.en{background:linear-gradient(#ce1124,#ce1124) center/100% 7px no-repeat,linear-gradient(#ce1124,#ce1124) center/7px 100% no-repeat #fff}
.es{background:linear-gradient(#c60b1e 25%,#ffc400 25% 75%,#c60b1e 75%)}.it{background:linear-gradient(90deg,#009246 33%,#fff 33% 66%,#ce2b37 66%)}
.de{background:linear-gradient(#000 33%,#d00 33% 66%,#ffce00 66%)}.fr{background:linear-gradient(90deg,#0055a4 33%,#fff 33% 66%,#ef4135 66%)}
.pt{background:linear-gradient(90deg,#046a38 40%,#da291c 40%)}.cl{color:#fff}.el{color:#ff9d2e}.ecl{color:#19d47e}
.p{border:1px solid var(--d);border-radius:10px;padding:0 10px;margin-top:8px}.p>summary{font-weight:700}.m{border-top:1px solid var(--d)}
.form{display:flex;justify-content:space-between;gap:8px;margin-top:8px;font-size:14px}u{display:inline-block;width:20px;text-align:center;border-radius:4px;margin-left:3px;text-decoration:none;color:#07170f;font-weight:700}
nav{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}nav a{min-width:0;gap:6px;padding:10px 6px;box-sizing:border-box}
nav a span{min-width:0;overflow-wrap:anywhere}nav a b{display:block;font-size:13px}nav a small{font-size:11px}nav em{display:none}
nav i{width:30px;height:24px;line-height:24px;font-size:22px;border-radius:5px}h1{font-size:26px}
u.w{background:var(--h)}u.d{background:#c9b458}u.l{background:#e06560}.pl{font-size:13px}
nav{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:18px 0}
section{display:none}section:target{display:block}summary{cursor:pointer;padding:10px 0;color:var(--h)}table{width:100%;border-collapse:collapse;font-size:14px}
td,th{padding:5px 2px;border-bottom:1px solid var(--d);text-align:right}td:first-child{text-align:left}.sub td{font-weight:700;padding-top:12px}details details{padding-left:4px}"""


BETS = r"""<!doctype html><html lang=bg><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Моите залози</title><style>__STYLE__
input,select,button{font:inherit;width:100%;box-sizing:border-box;padding:10px;margin:4px 0;border-radius:8px;border:1px solid var(--d);background:var(--card);color:var(--ink)}
button{background:var(--h);color:var(--bg);font-weight:700}.mini{width:auto;padding:4px 10px;margin:4px 6px 0 0;font-size:14px;background:var(--card);color:var(--ink)}
.g{color:var(--h)}.r{color:#d9534f}.track{height:8px;margin:4px 0 10px}.track i{display:block;height:8px;border-radius:4px;background:currentColor}</style>
<main><p><a href="./" style="color:var(--h)">← Прогнози</a></p><h1>Моите залози</h1>
<form id=f><select id=league></select><select id=pick></select>
<input id=home placeholder="Домакин" required><input id=away placeholder="Гост" required>
<select id=type><option value=res>Краен изход</option><option value=g>Голове</option><option value=corners>Корнери</option><option value=sot>Точни удари</option><option value=yellow>Жълти картони</option><option value=red>Червени картони</option><option value=btts>Гол/гол</option><option value=shots>Удари</option><option value=fouls>Фалове</option><option value=offsides>Засади</option><option value=saves>Спасявания</option><option value=other>Друг (отбелязвам ръчно)</option></select>
<select id=period><option value=All>Цял мач</option><option value=FirstHalf>1-во полувреме</option><option value=SecondHalf>2-ро полувреме</option></select>
<select id=pickres><option value=1>1 (домакин)</option><option value=X>X (равен)</option><option value=2>2 (гост)</option></select>
<select id=scope><option value=t>Общо в мача</option><option value=h>Само домакинът</option><option value=a>Само гостът</option></select>
<select id=dir><option value=o>Над</option><option value=u>Под</option></select><input id=line inputmode=decimal placeholder="Граница, напр. 1,5">
<select id=yes><option value=y>Да</option><option value=n>Не</option></select>
<input id=market placeholder="Опиши залога">
<button id=add type=button style="background:var(--card);color:var(--h)">+ Добави селекция (комбиниран залог)</button><div id=legs></div><input id=stake inputmode=decimal placeholder="Сума €" required>
<input id=odds inputmode=decimal placeholder="Коефициент" required><button>Запиши залога</button></form>
<div id=out></div>
<h2>Резервно копие</h2><p><small>Залозите се пазят само на този телефон.</small></p>
<button id=exp type=button>Копирай резервно копие</button><button id=imp type=button>Възстанови от копие</button></main>
<script>
const M=__MATCHES__, L=__LEAGUES__, $=id=>document.getElementById(id);
let bets=[];try{bets=JSON.parse(localStorage.getItem("bets"))||[]}catch(e){}
const save=()=>{try{localStorage.setItem("bets",JSON.stringify(bets))}catch(e){alert("Залогът не можа да се запише на телефона.")}draw()};
const esc=t=>String(t).replace(/[&<>"']/g,c=>"&#"+c.charCodeAt(0)+";");
const num=t=>parseFloat(String(t).replace(",","."));
const profit=b=>b.res=="w"?b.stake*(b.odds-1):b.res=="l"?-b.stake:0;
const money=v=>`<b class="${v<0?"r":"g"}">${v>0?"+":""}${v.toFixed(2)} €</b>`;
L.forEach(n=>$("league").add(new Option(n)));
function fill(){$("pick").innerHTML="";$("pick").add(new Option("Избери мач или попълни ръчно",""));
 M.forEach((m,i)=>{if(m.l==$("league").value)$("pick").add(new Option(`${m.d} ${m.h} – ${m.a}`,i))})}
$("league").onchange=fill;fill();
const show=()=>{const t=$("type").value,tot=!["res","btts","other"].includes(t);
 [["period",t!="other"],["pickres",t=="res"],["scope",tot],["dir",tot],["line",tot],["yes",t=="btts"],["market",t=="other"]].forEach(([i,on])=>$(i).hidden=!on)};
$("type").onchange=show;show();
let R={};
function settle(b){if(b.type!="combo")return one(b.mid,b,false);
 const r=b.legs.map(l=>one(b.mid,l,true));
 return r.includes("l")?"l":r.every(x=>x=="w")?"w":""}
function one(mid,b,inCombo){if(inCombo&&(b.type=="yellow"||b.type=="red"))return "";
 const d=(R[mid]||{})[b.period];if(!d||b.type=="other")return "";
 const v=d[b.type=="res"||b.type=="btts"?"g":b.type];if(!v||v.includes(null))return "";
 if(b.type=="res")return (v[0]>v[1]?"1":v[0]<v[1]?"2":"X")==b.pickres?"w":"l";
 if(b.type=="btts")return (v[0]>0&&v[1]>0)==(b.yes=="y")?"w":"l";
 const n=b.scope=="h"?v[0]:b.scope=="a"?v[1]:v[0]+v[1];
 return n==b.line&&!inCombo?"v":(n>b.line)==(b.dir=="o")?"w":"l"}
function auto(){let changed=false;bets.forEach(b=>{if(!b.res&&!b.manual){const r=settle(b);if(r){b.res=r;changed=true}}});if(changed)save()}
if(typeof fetch=="function")fetch("results.json",{cache:"no-store"}).then(r=>r.json()).then(d=>{R=d;auto()}).catch(()=>{});
$("pick").onchange=e=>{const m=M[e.target.value];if(m){$("home").value=m.h;$("away").value=m.a}};
$("f").onsubmit=e=>{e.preventDefault();const stake=num($("stake").value),odds=num($("odds").value);
 if(!(stake>0&&odds>1))return alert("Сумата трябва да е над 0, а коефициентът над 1.");
 const b={id:Date.now(),league:$("league").value,h:$("home").value.trim(),a:$("away").value.trim(),stake,odds,res:""};
 const m=M[$("pick").value];b.mid=m&&m.h==b.h&&m.a==b.a?m.id:"";
 if(legs.length)Object.assign(b,{type:"combo",team:"",legs,market:`Комбиниран (${legs.length} селекции)`});
 else{const one=leg();if(!one)return;Object.assign(b,one)}
 bets.push(b);legs=[];drawLegs();const lg=b.league;e.target.reset();$("league").value=lg;fill();show();save();auto()};
let legs=[];
function leg(){const v=i=>$(i).value,type=v("type"),line=num(v("line")),h=v("home").trim()||"Домакин",a=v("away").trim()||"Гост";
 const tot=!["res","btts","other"].includes(type);
 if(tot&&!(line>=0))return alert("Попълни границата, напр. 1,5.");
 if(type=="other"&&!v("market").trim())return alert("Опиши залога.");
 const per={All:"цял мач",FirstHalf:"1-во полувреме",SecondHalf:"2-ро полувреме"}[v("period")];
 const what={g:"голове",corners:"корнери",sot:"точни удари",yellow:"жълти картони",red:"червени картони",shots:"удари",fouls:"фалове",offsides:"засади",saves:"спасявания"}[type];
 const market=type=="other"?v("market").trim():type=="res"?`Изход ${v("pickres")}, ${per}`:type=="btts"?`Гол/гол ${v("yes")=="y"?"да":"не"}, ${per}`:`${{t:"Общо",h,a}[v("scope")]}: ${v("dir")=="o"?"над":"под"} ${line} ${what}, ${per}`;
 const team=type=="res"?{1:"h",2:"a"}[v("pickres")]||"":tot&&v("scope")!="t"?v("scope"):"";
 return {team,market,type,line,period:v("period"),pickres:v("pickres"),scope:v("scope"),dir:v("dir"),yes:v("yes")}}
function drawLegs(){$("legs").innerHTML=legs.map((l,i)=>`<div>${i+1}. ${esc(l.market)} <button type=button class=mini data-i=${i}>Махни</button></div>`).join("")}
$("add").onclick=()=>{const one=leg();if(one){legs.push(one);drawLegs();$("line").value="";$("market").value=""}};
$("legs").onclick=e=>{const i=e.target.dataset.i;if(i!==undefined){legs.splice(+i,1);drawLegs()}};
function group(title,keys){const g={};bets.filter(b=>b.res=="w"||b.res=="l").forEach(b=>keys(b).forEach(k=>{const x=g[k]=g[k]||{p:0,s:0,n:0,w:0};x.p+=profit(b);x.s+=b.stake;x.n++;x.w+=b.res=="w"}));
 const rows=Object.entries(g).sort((a,b)=>b[1].p-a[1].p),max=Math.max(1,...rows.map(r=>Math.abs(r[1].p/r[1].s*100)));
 return `<h2>${title}</h2><article>${rows.map(([k,x])=>{const roi=x.p/x.s*100;return `<div>${esc(k)}: ${money(x.p)} <small>${roi.toFixed(0)}% доходност, познати ${x.w}/${x.n}</small></div><div class="track ${roi<0?"r":"g"}"><i style="width:${Math.abs(roi)/max*100}%"></i></div>`}).join("")||"Още няма приключени залози."}</article>`}
function chart(){let t=0;const v=[0,...bets.filter(b=>b.res=="w"||b.res=="l").map(b=>t+=profit(b))];if(v.length<2)return "";
 const lo=Math.min(...v),span=Math.max(...v)-lo||1,y=x=>95-(x-lo)/span*90;
 return `<h2>Печалба във времето</h2><article><svg viewBox="0 0 300 100" width="100%"><line x1=0 x2=300 y1=${y(0)} y2=${y(0)} stroke="var(--d)"/><polyline fill=none stroke="var(--h)" stroke-width=2 points="${v.map((x,i)=>i/(v.length-1)*300+","+y(x)).join(" ")}"/></svg></article>`}
function draw(){const done=bets.filter(b=>b.res=="w"||b.res=="l"),st=done.reduce((a,b)=>a+b.stake,0),pr=done.reduce((a,b)=>a+profit(b),0),w=done.filter(b=>b.res=="w").length;
 $("out").innerHTML=`<h2>Общо</h2><article>Баланс: ${money(pr)}<br>Заложени: ${st.toFixed(2)} €<br>Доходност: ${st?(pr/st*100).toFixed(1):0}%<br>Познати: ${done.length?Math.round(w/done.length*100):0}% (${w}/${done.length})</article>`
 +chart()+group("По лиги",b=>[b.league])
 +"<h2>Залози</h2>"+[...bets].reverse().map(b=>`<article><b>${esc(b.h)} – ${esc(b.a)}</b><br>${esc(b.market)}<br>${(b.legs||[]).map(l=>`<small>${{w:"✅",l:"❌"}[one(b.mid,l,true)]||"▫️"} ${esc(l.market)}</small><br>`).join("")}<small>${b.stake} € при ${b.odds}</small> ${{w:"Печеливш "+money(profit(b)),l:"Губещ "+money(profit(b)),v:"Върнат"}[b.res]||"Чака"}<br>${[["w","Печеливш"],["l","Губещ"],["v","Върнат"],["x","Изтрий"]].map(([k,n])=>`<button class=mini data-id=${b.id} data-k=${k}>${n}</button>`).join("")}</article>`).join("")}
$("out").onclick=e=>{const {id,k}=e.target.dataset;if(!k)return;if(k=="x"){if(!confirm("Да изтрия ли залога?"))return;bets=bets.filter(b=>b.id!=id)}else{const b=bets.find(b=>b.id==id);b.res=k;b.manual=true}save()};
$("exp").onclick=()=>navigator.clipboard.writeText(JSON.stringify(bets)).then(()=>alert("Копирано. Постави го в Notes."));
$("imp").onclick=()=>{const t=prompt("Постави копието тук (замества сегашните залози):");if(!t)return;try{const d=JSON.parse(t);if(!Array.isArray(d))throw 0;bets=d.map(b=>({...b,id:+b.id,stake:+b.stake,odds:+b.odds}));save()}catch(e){alert("Копието е невалидно.")}};
draw();
</script></html>"""


def odds_get(db, path):
    """Bet365 коефициенти (5DollarFootballAPI, безплатен план: 60 заявки на час)."""
    stamp = time.time()
    calls = db["calls"] = [t for t in db.get("calls", []) if stamp - t < 3600]
    if not os.environ.get("ODDS_KEY") or len(calls) >= 55:
        return None
    calls.append(stamp)
    req = urllib.request.Request("https://api.5dollarfootballapi.com/v1" + path,
                                 headers={"Authorization": "Bearer " + os.environ["ODDS_KEY"], "User-Agent": "football-stats"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)["data"]
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as e:
        print("Коефициенти:", path, e)
        return None


def clean(name):
    text = unicodedata.normalize("NFKD", name.lower()).encode("ascii", "ignore").decode()
    return " ".join(w for w in text.replace("-", " ").replace(".", "").split() if w not in ("fc", "afc", "cf", "ac", "as", "sc"))


def alike(a, b):
    a, b = clean(a), clean(b)
    return a in b or b in a or difflib.SequenceMatcher(None, a, b).ratio() > 0.6


def update_odds(db, upcoming, now):
    store, days = db.setdefault("odds", {}), {}
    for f in sorted(upcoming, key=lambda f: f["time"]):
        m = f["raw"]
        start = dt.datetime.fromisoformat(f["time"].replace("Z", "+00:00"))
        if f["league"] not in TOP5 or start - now > dt.timedelta(days=4):
            continue
        entry = store.setdefault(m["id"], {"fid": None, "at": 0, "odds": {}})
        age = time.time() - entry["at"]
        if age < (1800 if start - now < dt.timedelta(minutes=100) else 6 * 3600):
            continue
        if not entry["fid"]:
            day = int(start.replace(hour=0, minute=0, second=0).timestamp())
            if day not in days:
                days[day] = odds_get(db, f"/fixtures?start_time={day}&end_time={day + 86400}&per_page=100") or []
            for x in days[day]:
                if (abs(x["kickoff_ts"] - start.timestamp()) <= 900 and alike(x["teams"]["home"]["name"], m["home_team"]["name"])
                        and alike(x["teams"]["away"]["name"], m["away_team"]["name"])):
                    entry["fid"] = x["id"]
        if not entry["fid"]:
            print("Няма коефициенти за:", m["home_team"]["name"], "-", m["away_team"]["name"])
            continue
        data = odds_get(db, f"/fixtures/{entry['fid']}/odds")
        if data and data.get("bookmakers"):
            entry["odds"], entry["at"] = data["bookmakers"][0]["odds"], time.time()


def freq(gh, ga, period, key, line):
    """Дял мачове с общо над границата, средно за двата отбора (леко свит към 50%)."""
    parts = []
    for games in (gh, ga):
        values = [sum(v) for m in games if (v := m["s"].get(period, {}).get(key)) and None not in v]
        if len(values) < 8:
            return None
        parts.append((sum(v > line for v in values) + 2) / (len(values) + 4))
    return sum(parts) / 2


def candidates(odds, p, lh, la, gh, ga):
    """(група, описание, пазар, период, граница, страна, вероятност, коефициент)"""
    def price(name):
        x = odds.get(name) or {}
        return (x.get("closing") or x.get("opening") or {}) if isinstance(x, dict) else {}
    out = []
    one = price("1x2")
    for k, key, label in (("1", "home", "Победа домакин"), ("X", "draw", "Равен"), ("2", "away", "Победа гост")):
        out.append(("изход", label, "res", "All", 0, k, p[k] / 100, one.get(key)))
    both = price("btts")
    out.append(("гол/гол", "Гол/гол: да", "btts", "All", 0, "y", p["btts"] / 100, both.get("yes")))
    out.append(("гол/гол", "Гол/гол: не", "btts", "All", 0, "n", 1 - p["btts"] / 100, both.get("no")))
    ladder = {x["line"]: (x.get("closing") or x.get("opening") or {}) for x in odds.get("goal_line_fixed") or [] if x}
    total = lh + la
    for line in (1.5, 2.5, 3.5):
        over = 1 - sum(math.exp(-total) * total ** k / math.factorial(k) for k in range(int(line) + 1))
        for side, prob, word in (("o", over, "Над"), ("u", 1 - over, "Под")):
            out.append(("голове", f"{word} {line} гола", "g", "All", line, side, prob, ladder.get(line, {}).get("over" if side == "o" else "under")))
    for market, key, period, group, what in (("corner_line", "corners", "All", "корнери", "корнера"),
                                             ("corner_line_half", "corners", "FirstHalf", "корнери 1П", "корнера (1-во полувреме)"),
                                             ("goal_line_half", "g", "FirstHalf", "голове 1П", "гола (1-во полувреме)")):
        x = price(market)
        line = x.get("line")
        if line is None or line % 1 != 0.5:
            continue
        over = freq(gh, ga, period, key, line)
        if over is not None:
            out.append((group, f"Над {line} {what}", key, period, line, "o", over, x.get("over")))
            out.append((group, f"Под {line} {what}", key, period, line, "u", 1 - over, x.get("under")))
    return out


def choose(found):
    keys = ("group", "label", "type", "period", "line", "side", "p", "odds")
    good = [c for c in found if c[7] and 1.25 <= c[7] <= 4 and c[6] >= 0.45 and 0.05 <= c[6] * c[7] - 1 <= 0.25]
    if not any(c[7] for c in found):  # няма коефициенти: само най-вероятните
        good = [c[:7] + (None,) for c in found if c[6] >= 0.7]
    good.sort(key=lambda c: (c[6] * c[7] if c[7] else c[6]), reverse=True)
    picks, used = [], set()
    for c in good:
        if c[0] not in used and len(picks) < 5:
            used.add(c[0])
            picks.append(dict(zip(keys, c)))
    return picks


def sure_picks(f, gh, ga, hn, an):
    """Случило се в поне 13 от 15 мача (85%+), без значение от коефициента."""
    found = {}
    for period, period_name in PERIODS:
        half = 0 if period == "All" else 1
        for key, market, own_lines, total_lines in MARKETS:
            if key in ("yellow", "red", "fouls", "offsides", "saves"):
                continue
            for scope, sides, lines in (("t", ((f["h"], gh), (f["a"], ga)), total_lines[half]),
                                        ("h", ((f["h"], gh),), own_lines[half]), ("a", ((f["a"], ga),), own_lines[half])):
                for line in lines:
                    if (key, scope, period, line) == ("g", "t", "All", 0.5):
                        continue
                    counts = []
                    for team, games in sides:
                        data = pairs(games, team, period, key)
                        values = [a + b if scope == "t" else a for a, b in data]
                        counts.append((sum(v > line for v in values), len(values)))
                    if all(n >= 10 and hit / n >= 0.85 for hit, n in counts):
                        who = {"t": "Общо", "h": hn, "a": an}[scope]
                        found[(key, scope, period)] = {  # по-високата граница замества по-ниската
                            "label": f"{html.escape(who)}: {market.lower()} над {line}, {period_name.lower()}",
                            "type": key, "period": period, "line": line, "side": "o", "scope": scope, "odds": None,
                            "p": sum(h / n for h, n in counts) / len(counts),
                            "count": " и ".join(f"{h}/{n}" for h, n in counts)}
    return sorted(found.values(), key=lambda x: (-x["p"], -x["line"]))[:5]


def add_prices(sure, found):
    prices = {(c[2], c[3], c[4], c[5]): c[7] for c in found if c[7]}
    for x in sure:
        if x["scope"] == "t":
            x["odds"] = prices.get((x["type"], x["period"], x["line"], x["side"]))


def build_combos(db, now):
    """По една комбинация от 2 и от 3 селекции на ден, всяка от различен мач."""
    stamp = now.strftime("%Y-%m-%dT%H:%M")
    days = {}
    for mid, h in db.get("history", {}).items():
        best = [x for x in h.get("sure", []) if x["odds"]]
        if best:
            days.setdefault(h["time"][:10], []).append((h["time"][:16], mid, h, max(best, key=lambda x: x["p"])))
    combos = db.setdefault("combos", {})
    for day, legs in days.items():
        if any(k.startswith(day) and c["start"] <= stamp for k, c in combos.items()):
            continue  # денят вече е започнал: комбинациите не се променят
        legs = sorted((l for l in legs if l[0] > stamp), key=lambda l: -l[3]["p"])
        for size in (2, 3):
            if len(legs) >= size:
                use = legs[:size]
                combos[f"{day}-{size}"] = {"start": min(l[0] for l in use), "legs": [
                    dict(l[3], mid=l[1], match=f"{l[2]['h']} – {l[2]['a']}") for l in use]}


def combo_cards(db):
    cards, won, done, units = "", 0, 0, 0
    for key, c in sorted(db.get("combos", {}).items(), reverse=True):
        rows, results, odds = "", [], 1
        for x in c["legs"]:
            stats = db["matches"].get(x["mid"], {}).get("s")
            r = verdict(x, stats) if stats else ""
            results.append(r)
            odds *= x["odds"]
            rows += (f"<tr><td>{ {'w': '✅', 'l': '❌'}.get(r, '⏳')} {html.escape(x['match'])}<br><small>{x['label']}</small></td>"
                     f"<td>{x['odds']}</td></tr>")
        state = "❌" if "l" in results else "✅" if all(r == "w" for r in results) else "⏳"
        if state != "⏳":
            done, won = done + 1, won + (state == "✅")
            units += odds - 1 if state == "✅" else -1
        cards += (f"<article><b>{state} {key[8:10]}.{key[5:7]}, {len(c['legs'])} селекции, коеф. {odds:.2f}</b>"
                  f"<table>{rows}</table></article>")
    total = f"Комбинации: познати {won} от {done}, при 1 € на залог {units:+.2f} €."
    return total, f"<h2>Комбинации по статистика</h2>{cards or '<p>Още няма.</p>'}"


def verdict(pick, stats):
    value = stats.get(pick["period"], {}).get("g" if pick["type"] in ("res", "btts") else pick["type"])
    if not value or None in value:
        return ""
    a, b = value
    if pick.get("scope") in ("h", "a"):
        return "w" if (a if pick["scope"] == "h" else b) > pick["line"] else "l"
    if pick["type"] == "res":
        return "w" if ("1" if a > b else "2" if b > a else "X") == pick["side"] else "l"
    if pick["type"] == "btts":
        return "w" if (a > 0 and b > 0) == (pick["side"] == "y") else "l"
    return "w" if (a + b > pick["line"]) == (pick["side"] == "o") else "l"


def pick_row(x, mark=""):
    if "count" in x:
        price = f" <small>коеф. {x['odds']}</small>" if x.get("odds") else ""
        return f"<tr><td>{mark} {x['label']}</td><td>{x['count']}{price}</td></tr>"
    price = f"коеф. {x['odds']}" if x["odds"] else "без коеф."
    return f"<tr><td>{mark} {x['label']}</td><td>{round(100 * x['p'])}% <small>{price}</small></td></tr>"


def history_page(db):
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M")
    past, future, tally = "", "", {"picks": [0, 0], "sure": [0, 0]}
    units = {"picks": 0, "sure": 0}
    entries = db.get("history", {}).items()
    ahead = sorted((e for e in entries if e[1]["time"][:16] > now), key=lambda e: e[1]["time"])
    behind = sorted((e for e in entries if e[1]["time"][:16] <= now), key=lambda e: e[1]["time"], reverse=True)
    for mid, h in ahead + behind:
        stats = db["matches"].get(mid, {}).get("s")
        score = "%d : %d" % tuple(stats["All"]["g"]) if stats else ""
        tables = ""
        for kind, title in (("picks", "По коефициент"), ("sure", "По статистика")):
            rows = ""
            for x in h.get(kind, []):
                r = verdict(x, stats) if stats else ""
                if r:
                    tally[kind][0] += r == "w"
                    tally[kind][1] += 1
                    if x["odds"]:
                        units[kind] += x["odds"] - 1 if r == "w" else -1
                rows += pick_row(x, {"w": "✅", "l": "❌"}.get(r, "⏳"))
            if rows:
                tables += f"<p><b>{title}</b></p><table>{rows}</table>"
        card = (f"<article><h3>{html.escape(h['h'])} – {html.escape(h['a'])}</h3><small>{h['time'][8:10]}.{h['time'][5:7]}, "
                f"{h['l']}</small><br><b>{score}</b>{tables}</article>")
        if h["time"][:16] > now:
            future += card
        else:
            past += card
    total = (f"По коефициент: познати {tally['picks'][0]} от {tally['picks'][1]}, при 1 € на залог {units['picks']:+.2f} €.<br>"
             f"По статистика: познати {tally['sure'][0]} от {tally['sure'][1]}, при 1 € на залог с коефициент {units['sure']:+.2f} €.<br>")
    combo_total, combo_html = combo_cards(db)
    total += combo_total
    rows = (f"<details><summary>Предстоящи ({len(ahead)}), най-близките са първи</summary>{future}</details>"
            f"{combo_html}<h2>Изиграни</h2>{past or '<p>Още няма.</p>'}")
    return ("<!doctype html><html lang=bg><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>История</title><style>{STYLE}</style><main><p><a href='./' style='color:var(--h)'>← Прогнози</a></p>"
            f"<h1>История на препоръките</h1><p>{total}</p>{rows}</main></html>")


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
    since = (now - dt.timedelta(days=14)).strftime("%Y-%m-%d")
    recent = [m for m in finished if m["time"][:10] >= since]
    needed.update({m["raw"]["id"]: m for m in recent})
    names = db.setdefault("names", {})
    needed.update({m["raw"]["id"]: m for f in upcoming for m in meetings(f, finished)})
    print(f"Предстоящи: {len(upcoming)}, нужни мачове: {len(needed)}")
    for mid, m in needed.items():
        if db["matches"].get(mid, {}).get("v") != 2:
            stats, events = get(f"/matches/{mid}/stats"), get(f"/matches/{mid}/events")
            if stats and events:
                db["matches"][mid] = {k: m[k] for k in ("league", "time", "h", "a")}
                db["matches"][mid]["s"] = parse(m["raw"], stats, events)
                db["matches"][mid]["v"] = 2
                db["matches"][mid]["cards"] = [e["player"]["id"] for e in events["events"]
                                               if e["event_type"] == "yellowcard" and e.get("player")]
        if mid in db["matches"] and not db["matches"][mid].get("p"):
            db["matches"][mid]["p"] = players(mid, names)
        if mid in db["matches"] and "ref" not in db["matches"][mid]:
            info = get(f"/matches/{mid}")
            if info:
                db["matches"][mid]["ref"] = info.get("referee")

    stored = list(db["matches"].values())
    update_odds(db, upcoming, now)
    sofia = ZoneInfo("Europe/Sofia")
    sections, current, body = {}, None, ""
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
        start = dt.datetime.fromisoformat(f["time"].replace("Z", "+00:00"))
        fh = fa = 1
        note = "Стартовите състави още не са обявени."
        if start - now < dt.timedelta(minutes=100):
            lu = get(f"/matches/{m['id']}/lineups") or {}
            sides = [lu.get("home") or {}, lu.get("away") or {}]
            if all(x.get("confirmed") and x.get("starters") for x in sides):
                xi = [[y["player_id"] for y in x["starters"]] for x in sides]
                (fh, mh), (fa, ma) = lineup_factor(f["h"], gh, xi[0], names), lineup_factor(f["a"], ga, xi[1], names)
                gone = ", ".join(mh + ma)
                note = "✅ Отчетени са официалните състави." + (f" Липсват: {html.escape(gone)}." if gone else "")
        p = predict(home_avg * ah * da * fh, away_avg * aa * dh * fa)
        if gh and ga:
            db["log"][m["id"]] = p
        if f["league"] != current:
            current = f["league"]
            body = sections[current] = ""
        when = dt.datetime.fromisoformat(f["time"].replace("Z", "+00:00")).astimezone(sofia)
        hn, an = m["home_team"]["name"], m["away_team"]["name"]
        odds = db["odds"].get(m["id"], {}).get("odds", {})
        picks = choose(candidates(odds, p, home_avg * ah * da * fh, away_avg * aa * dh * fa, gh, ga))
        sure = sure_picks(f, gh, ga, hn, an)
        add_prices(sure, candidates(odds, p, home_avg * ah * da * fh, away_avg * aa * dh * fa, gh, ga))
        if gh and ga and (picks or sure):
            db.setdefault("history", {})[m["id"]] = {"l": f["league"], "h": hn, "a": an, "time": f["time"], "picks": picks, "sure": sure}
        if odds:
            title = "Препоръчани залози (Bet365)"
            empty = "<tr><td>Няма залог с достатъчна стойност.</td></tr>"
        else:
            title, empty = "Най-вероятни (няма коефициенти)", "<tr><td>Няма.</td></tr>"
        advice = f"<p><b>{title}</b></p><table>{''.join(pick_row(x) for x in picks) or empty}</table>"
        advice += ("<p><b>По статистика (13 от 15 и повече)</b></p><table>"
                   + ("".join(pick_row(x) for x in sure) or "<tr><td>Няма.</td></tr>") + "</table>")
        form, half = overview(f, hn, an, gh, ga, finished)
        sections[current] += (f"<article><h3>{html.escape(hn)} – {html.escape(an)}</h3><small>{when:%d.%m, %H:%M}</small><br><small>{note}</small>"
                 f"<div class=bar><i style='flex:{p['1']};background:var(--h)'></i><i style='flex:{p['X']};background:var(--d)'></i>"
                 f"<i style='flex:{p['2']};background:var(--a)'></i></div>"
                 f"<div>1: <b>{p['1']}%</b> &nbsp; X: <b>{p['X']}%</b> &nbsp; 2: <b>{p['2']}%</b></div>"
                 f"<div>Над 1,5: {p['o15']}% &nbsp; Над 2,5: {p['o25']}% &nbsp; Гол/гол: {p['btts']}%</div>"
                 + form
                 + panel(m["id"], "💡 Препоръки", advice + strong([(f["h"], hn, gh), (f["a"], an, ga)]))
                 + panel(m["id"], "📊 Статистика", half
                         + compare([(f["h"], hn, gh), (f["a"], an, ga)], f"Последни {max(len(gh), len(ga))} мача")
                         + compare([(f["h"], hn, [x for x in gh if x["h"] == f["h"]]), (f["a"], an, [x for x in ga if x["a"] == f["a"]])],
                                   "Домакинът у дома, гостът навън"))
                 + panel(m["id"], "👥 Играчи", squad(f, hn, an, gh, ga, names))
                 + panel(m["id"], "ℹ️ Съдия и двубои", extras(f, gh, ga, finished, db)) + "</article>")

    lands = [("en", "Англия"), ("en", "Англия, 2-ра дивизия"), ("es", "Испания"), ("it", "Италия"), ("de", "Германия"), ("fr", "Франция"), ("pt", "Португалия"), ("cl", "UEFA"), ("cl el", "UEFA"), ("cl ecl", "UEFA")]
    card = lambda href, icon, title, under: f"<a href='{href}'>{icon}<span><b>{title}</b><small>{under}</small></span><em>›</em></a>"
    menu = "".join(card(f"#l{i}", f"<i class='flag {lands[i][0]}'>{'★' if lands[i][0].startswith('cl') else ''}</i>", name, lands[i][1])
                   for i, name in enumerate(order))
    menu += card("bets.html", "<i>📊</i>", "Моите залози", "Статистика и резултати")
    menu += card("history.html", "<i>🕘</i>", "История", "Предишни прогнози")
    body = f"<nav class=home>{menu}</nav>" + "".join(
        f"<section id=l{i}><p><a class=back href='#'>← Всички лиги</a></p><h2>{name}</h2>"
        f"{sections.get(name) or '<p>Няма мачове в следващите 15 дни.</p>'}</section>"
        for i, name in enumerate(order))
    results = {f["raw"]["id"]: db["matches"][f["raw"]["id"]]["s"] for f in recent if f["raw"]["id"] in db["matches"]}
    games = [{"id": f["raw"]["id"], "l": f["league"], "h": f["raw"]["home_team"]["name"], "a": f["raw"]["away_team"]["name"],
              "d": f"{f['time'][8:10]}.{f['time'][5:7]}"} for f in sorted(recent + upcoming, key=lambda f: f["time"])]
    os.makedirs("site", exist_ok=True)
    json.dump(results, open("site/results.json", "w"))
    with open("site/bets.html", "w", encoding="utf-8") as out:
        out.write(BETS.replace("__STYLE__", STYLE).replace("__LEAGUES__", json.dumps(order + ["Друга"], ensure_ascii=False))
                  .replace("__MATCHES__", json.dumps(games, ensure_ascii=False).replace("<", "\\u003c")))
    build_combos(db, now)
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
                  f"<style>{STYLE}</style><main><h1>⚽ Футболни прогнози</h1>"
                  f"<small class=home>Обновено {now.astimezone(sofia):%d.%m.%Y, %H:%M}. {record} Прогнозите са вероятности, не сигурни резултати. "
                  "В европейските турнири сравнението между различни първенства е по-неточно.</small>"
                  f"{body}<p><small>Коефициенти: <a href='https://5dollarfootballapi.com'>Football data by 5DollarFootballAPI</a></small></p></main></html>")
    with open("site/history.html", "w", encoding="utf-8") as out:
        out.write(history_page(db))
    json.dump(db, open("data.json", "w"), separators=(",", ":"))


if __name__ == "__main__":
    main()
