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
        value = {}
        for x in pl:
            if x["team_id"] == team:
                found = {v["key"]: v["stat"].get("value") for g in x["stats"] for v in g["stats"].values()}
                c = found.get("xg_and_xa", found.get("expected_goals")) or 0
                if c:
                    value[x["player"]["id"]] = round(c, 2)
        out[side] = {"xi": [x["player_id"] for x in starters], "c": value}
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
    rows = "".join(r for _, r in found) or "<tr><td>Няма такива.</td></tr>"
    return f"<details><summary>Над 80%: {len(found)} пазара</summary><table>{rows}</table></details>"


STYLE = """:root{color-scheme:light dark;--bg:#f3f6f4;--card:#fff;--ink:#10231a;--mute:#5d7066;--h:#14734a;--d:#c9d3cd;--a:#23466e}
@media(prefers-color-scheme:dark){:root{--bg:#0e1b15;--card:#172920;--ink:#e9f2ec;--mute:#9db2a6;--h:#3fbd82;--d:#43594d;--a:#6c9bd2}}
body{margin:0;padding:16px;background:var(--bg);color:var(--ink);font:16px/1.45 'Sofia Sans',system-ui,sans-serif}
main{max-width:640px;margin:auto}h2{margin:28px 0 8px}article{background:var(--card);border-radius:12px;padding:14px;margin:10px 0}
h3{margin:0;font-size:18px}small,.avg,th{color:var(--mute)}.bar{display:flex;height:10px;margin:10px 0 4px;gap:2px}
nav{display:flex;flex-wrap:wrap;gap:8px;margin:18px 0}nav a{background:var(--card);color:var(--h);padding:10px 14px;border-radius:20px;text-decoration:none;font-weight:700}
section{display:none}section:target{display:block}summary{cursor:pointer;padding:10px 0;color:var(--h)}table{width:100%;border-collapse:collapse;font-size:14px}
td,th{padding:5px 2px;border-bottom:1px solid var(--d);text-align:right}td:first-child{text-align:left}.sub td{font-weight:700;padding-top:12px}details details{padding-left:4px}"""


BETS = r"""<!doctype html><html lang=bg><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Моите залози</title><style>__STYLE__
input,select,button{font:inherit;width:100%;box-sizing:border-box;padding:10px;margin:4px 0;border-radius:8px;border:1px solid var(--d);background:var(--card);color:var(--ink)}
button{background:var(--h);color:var(--bg);font-weight:700}.mini{width:auto;padding:4px 10px;margin:4px 6px 0 0;font-size:14px;background:var(--card);color:var(--ink)}
.g{color:var(--h)}.r{color:#d9534f}.track{height:8px;margin:4px 0 10px}.track i{display:block;height:8px;border-radius:4px;background:currentColor}</style>
<main><p><a href="./" style="color:var(--h)">← Прогнози</a></p><h1>Моите залози</h1>
<form id=f><select id=pick><option value="">Избери мач или попълни ръчно</option></select>
<select id=league></select><input id=home placeholder="Домакин" required><input id=away placeholder="Гост" required>
<select id=type><option value=res>Краен изход</option><option value=g>Голове</option><option value=corners>Корнери</option><option value=sot>Точни удари</option><option value=yellow>Жълти картони</option><option value=red>Червени картони</option><option value=btts>Гол/гол</option><option value=other>Друг (отбелязвам ръчно)</option></select>
<select id=period><option value=All>Цял мач</option><option value=FirstHalf>1-во полувреме</option><option value=SecondHalf>2-ро полувреме</option></select>
<select id=pickres><option value=1>1 (домакин)</option><option value=X>X (равен)</option><option value=2>2 (гост)</option></select>
<select id=scope><option value=t>Общо в мача</option><option value=h>Само домакинът</option><option value=a>Само гостът</option></select>
<select id=dir><option value=o>Над</option><option value=u>Под</option></select><input id=line inputmode=decimal placeholder="Граница, напр. 1,5">
<select id=yes><option value=y>Да</option><option value=n>Не</option></select>
<input id=market placeholder="Опиши залога"><input id=stake inputmode=decimal placeholder="Сума €" required>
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
M.forEach((m,i)=>$("pick").add(new Option(`${m.d} ${m.h} – ${m.a}`,i)));
const show=()=>{const t=$("type").value,tot=!["res","btts","other"].includes(t);
 [["period",t!="other"],["pickres",t=="res"],["scope",tot],["dir",tot],["line",tot],["yes",t=="btts"],["market",t=="other"]].forEach(([i,on])=>$(i).hidden=!on)};
$("type").onchange=show;show();
let R={};
function settle(b){const d=(R[b.mid]||{})[b.period];if(!d||b.type=="other")return "";
 const v=d[b.type=="res"||b.type=="btts"?"g":b.type];if(!v||v.includes(null))return "";
 if(b.type=="res")return (v[0]>v[1]?"1":v[0]<v[1]?"2":"X")==b.pickres?"w":"l";
 if(b.type=="btts")return (v[0]>0&&v[1]>0)==(b.yes=="y")?"w":"l";
 const n=b.scope=="h"?v[0]:b.scope=="a"?v[1]:v[0]+v[1];
 return n==b.line?"v":(n>b.line)==(b.dir=="o")?"w":"l"}
function auto(){let changed=false;bets.forEach(b=>{if(!b.res&&!b.manual){const r=settle(b);if(r){b.res=r;changed=true}}});if(changed)save()}
if(typeof fetch=="function")fetch("results.json",{cache:"no-store"}).then(r=>r.json()).then(d=>{R=d;auto()}).catch(()=>{});
$("pick").onchange=e=>{const m=M[e.target.value];if(m){$("league").value=m.l;$("home").value=m.h;$("away").value=m.a}};
$("f").onsubmit=e=>{e.preventDefault();const stake=num($("stake").value),odds=num($("odds").value);
 if(!(stake>0&&odds>1))return alert("Сумата трябва да е над 0, а коефициентът над 1.");
 const v=i=>$(i).value,type=v("type"),line=num(v("line")),m=M[v("pick")],h=v("home").trim(),a=v("away").trim();
 const tot=!["res","btts","other"].includes(type);
 if(tot&&!(line>=0))return alert("Попълни границата, напр. 1,5.");
 if(type=="other"&&!v("market").trim())return alert("Опиши залога.");
 const per={All:"цял мач",FirstHalf:"1-во полувреме",SecondHalf:"2-ро полувреме"}[v("period")];
 const what={g:"голове",corners:"корнери",sot:"точни удари",yellow:"жълти картони",red:"червени картони"}[type];
 const market=type=="other"?v("market").trim():type=="res"?`Изход ${v("pickres")}, ${per}`:type=="btts"?`Гол/гол ${v("yes")=="y"?"да":"не"}, ${per}`:`${{t:"Общо",h,a}[v("scope")]}: ${v("dir")=="o"?"над":"под"} ${line} ${what}, ${per}`;
 const team=type=="res"?{1:"h",2:"a"}[v("pickres")]||"":tot&&v("scope")!="t"?v("scope"):"";
 const same=m&&m.h==h&&m.a==a;
 bets.push({id:Date.now(),mid:same?m.id:"",league:v("league"),h,a,team,market,type,line,period:v("period"),pickres:v("pickres"),scope:v("scope"),dir:v("dir"),yes:v("yes"),stake,odds,res:""});
 e.target.reset();show();save();auto()};
function group(title,keys){const g={};bets.filter(b=>b.res=="w"||b.res=="l").forEach(b=>keys(b).forEach(k=>{const x=g[k]=g[k]||{p:0,s:0,n:0,w:0};x.p+=profit(b);x.s+=b.stake;x.n++;x.w+=b.res=="w"}));
 const rows=Object.entries(g).sort((a,b)=>b[1].p-a[1].p),max=Math.max(1,...rows.map(r=>Math.abs(r[1].p/r[1].s*100)));
 return `<h2>${title}</h2><article>${rows.map(([k,x])=>{const roi=x.p/x.s*100;return `<div>${esc(k)}: ${money(x.p)} <small>${roi.toFixed(0)}% доходност, познати ${x.w}/${x.n}</small></div><div class="track ${roi<0?"r":"g"}"><i style="width:${Math.abs(roi)/max*100}%"></i></div>`}).join("")||"Още няма приключени залози."}</article>`}
function chart(){let t=0;const v=[0,...bets.filter(b=>b.res=="w"||b.res=="l").map(b=>t+=profit(b))];if(v.length<2)return "";
 const lo=Math.min(...v),span=Math.max(...v)-lo||1,y=x=>95-(x-lo)/span*90;
 return `<h2>Печалба във времето</h2><article><svg viewBox="0 0 300 100" width="100%"><line x1=0 x2=300 y1=${y(0)} y2=${y(0)} stroke="var(--d)"/><polyline fill=none stroke="var(--h)" stroke-width=2 points="${v.map((x,i)=>i/(v.length-1)*300+","+y(x)).join(" ")}"/></svg></article>`}
function draw(){const done=bets.filter(b=>b.res=="w"||b.res=="l"),st=done.reduce((a,b)=>a+b.stake,0),pr=done.reduce((a,b)=>a+profit(b),0),w=done.filter(b=>b.res=="w").length;
 $("out").innerHTML=`<h2>Общо</h2><article>Баланс: ${money(pr)}<br>Заложени: ${st.toFixed(2)} €<br>Доходност: ${st?(pr/st*100).toFixed(1):0}%<br>Познати: ${done.length?Math.round(w/done.length*100):0}% (${w}/${done.length})</article>`
 +chart()+group("По лиги",b=>[b.league])+group("По отбори",b=>b.team?[b[b.team]]:[b.h,b.a])
 +"<h2>Залози</h2>"+[...bets].reverse().map(b=>`<article><b>${esc(b.h)} – ${esc(b.a)}</b><br>${esc(b.market)}<br><small>${b.stake} € при ${b.odds}</small> ${{w:"Печеливш "+money(profit(b)),l:"Губещ "+money(profit(b)),v:"Върнат"}[b.res]||"Чака"}<br>${[["w","Печеливш"],["l","Губещ"],["v","Върнат"],["x","Изтрий"]].map(([k,n])=>`<button class=mini data-id=${b.id} data-k=${k}>${n}</button>`).join("")}</article>`).join("")}
$("out").onclick=e=>{const {id,k}=e.target.dataset;if(!k)return;if(k=="x"){if(!confirm("Да изтрия ли залога?"))return;bets=bets.filter(b=>b.id!=id)}else{const b=bets.find(b=>b.id==id);b.res=k;b.manual=true}save()};
$("exp").onclick=()=>navigator.clipboard.writeText(JSON.stringify(bets)).then(()=>alert("Копирано. Постави го в Notes."));
$("imp").onclick=()=>{const t=prompt("Постави копието тук (замества сегашните залози):");if(!t)return;try{const d=JSON.parse(t);if(!Array.isArray(d))throw 0;bets=d.map(b=>({...b,id:+b.id,stake:+b.stake,odds:+b.odds}));save()}catch(e){alert("Копието е невалидно.")}};
draw();
</script></html>"""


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
    print(f"Предстоящи: {len(upcoming)}, нужни мачове: {len(needed)}")
    for mid, m in needed.items():
        if mid not in db["matches"]:
            stats, events = get(f"/matches/{mid}/stats"), get(f"/matches/{mid}/events")
            if stats and events:
                db["matches"][mid] = {k: m[k] for k in ("league", "time", "h", "a")}
                db["matches"][mid]["s"] = parse(m["raw"], stats, events)
        if mid in db["matches"] and not db["matches"][mid].get("p"):
            db["matches"][mid]["p"] = players(mid, names)

    stored = list(db["matches"].values())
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
        sections[current] += (f"<article><h3>{html.escape(hn)} – {html.escape(an)}</h3><small>{when:%d.%m, %H:%M}</small><br><small>{note}</small>"
                 f"<div class=bar><i style='flex:{p['1']};background:var(--h)'></i><i style='flex:{p['X']};background:var(--d)'></i>"
                 f"<i style='flex:{p['2']};background:var(--a)'></i></div>"
                 f"<div>1: <b>{p['1']}%</b> &nbsp; X: <b>{p['X']}%</b> &nbsp; 2: <b>{p['2']}%</b></div>"
                 f"<div>Над 1,5: {p['o15']}% &nbsp; Над 2,5: {p['o25']}% &nbsp; Гол/гол: {p['btts']}%</div>"
                 + strong([(f["h"], hn, gh), (f["a"], an, ga)])
                 + compare([(f["h"], hn, gh), (f["a"], an, ga)], f"Статистика: последни {max(len(gh), len(ga))} мача")
                 + compare([(f["h"], hn, [x for x in gh if x["h"] == f["h"]]), (f["a"], an, [x for x in ga if x["a"] == f["a"]])],
                           "Домакинът у дома, гостът навън") + "</article>")

    menu = "".join(f"<a href='#l{i}'>{name}</a>" for i, name in enumerate(order))
    body = f"<nav>{menu}<a href='bets.html'>Моите залози</a></nav>" + "".join(
        f"<section id=l{i}><h2>{name}</h2>{sections.get(name) or '<p>Няма мачове в следващите 15 дни.</p>'}</section>"
        for i, name in enumerate(order))
    results = {f["raw"]["id"]: db["matches"][f["raw"]["id"]]["s"] for f in recent if f["raw"]["id"] in db["matches"]}
    games = [{"id": f["raw"]["id"], "l": f["league"], "h": f["raw"]["home_team"]["name"], "a": f["raw"]["away_team"]["name"],
              "d": f"{f['time'][8:10]}.{f['time'][5:7]}"} for f in sorted(recent + upcoming, key=lambda f: f["time"])]
    os.makedirs("site", exist_ok=True)
    json.dump(results, open("site/results.json", "w"))
    with open("site/bets.html", "w", encoding="utf-8") as out:
        out.write(BETS.replace("__STYLE__", STYLE).replace("__LEAGUES__", json.dumps(order + ["Друга"], ensure_ascii=False))
                  .replace("__MATCHES__", json.dumps(games, ensure_ascii=False).replace("<", "\\u003c")))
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
                  f"{body}</main></html>")
    json.dump(db, open("data.json", "w"), separators=(",", ":"))


if __name__ == "__main__":
    main()
