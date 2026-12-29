#!/usr/bin/env python3
"""Bouwt de filmcatalogus voor CineCue: ~3000 films met regisseur, thema's, IMDb en awards,
plus posters (klein formaat) in blokken. Gebruik:  python3 catalog_build.py

- Hergebruikt cache.json van build_data.py (dus jouw ~1200 films zijn al binnen).
- OMDb (IMDb-rating + awards) heeft een daglimiet van 1000. Dit script doet er max. 950 per run;
  draai het de volgende dag opnieuw voor de rest. Films zonder IMDb tonen tijdelijk de TMDB-rating.
- Zet je nieuwste Letterboxd-CSV's (watched, ratings, diary, watchlist) in deze map; nieuwe films komen er dan vanzelf bij.
- Schrijft: catalog.json, catalog-posters-0..N.json, demo.json, en werkt filmkeuze-site/ bij.
"""
import base64, csv, difflib, gzip, json, os, re, shutil, sys, time, urllib.parse, urllib.request, urllib.error
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
# Op GitHub komen de sleutels uit de geheimen van de repository, op je Mac uit keys.json.
if os.environ.get("TMDB_KEY"):
    TMDB, OMDB = os.environ["TMDB_KEY"].strip(), os.environ.get("OMDB_KEY", "").strip()
elif os.path.exists(os.path.join(HERE, "keys.json")):
    keys = json.load(open(os.path.join(HERE, "keys.json")))
    TMDB, OMDB = keys["tmdb"], keys["omdb"]
else:
    sys.exit("Geen TMDB-sleutel gevonden (geheim TMDB_KEY of keys.json).")
ONLINE = bool(os.environ.get("GITHUB_ACTIONS"))      # de site laadt posters rechtstreeks van TMDB
OMDB_MAX = 950
CACHE_P = os.path.join(HERE, "cache.json")
SEED_P = os.path.join(HERE, "startcache.json.gz")
if os.path.exists(CACHE_P): cache = json.load(open(CACHE_P))
elif os.path.exists(SEED_P): cache = json.loads(gzip.open(SEED_P).read())
else: cache = {"tmdb": {}, "omdb": {}, "match": {}}


def makers(d):
    """Componist, camera, hoofdrollen, scenario en studio's als [TMDB-nummer, naam]; het nummer houdt naamgenoten uit elkaar."""
    cr = d.get("credits") or {}
    crew = cr.get("crew", [])
    def pick(rows, n):
        out = []
        for x in rows:
            if x.get("id") and x.get("name") and [x["id"], x["name"]] not in out: out.append([x["id"], x["name"]])
        return out[:n]
    def job(n, *steps):                 # de eerste stap die iets oplevert telt; latere stappen zijn oudere TMDB-benamingen
        return next((o for o in (pick([c for c in crew if c.get("job") in st], n) for st in steps) if o), [])
    cast = sorted((c for c in cr.get("cast", []) if not re.search(r"uncredited|archive", c.get("character") or "", re.I)), key=lambda c: c.get("order", 999))
    return {"cp": job(2, ("Original Music Composer",), ("Music", "Composer")), "dp": job(2, ("Director of Photography",), ("Cinematography",)),
            "ac": pick(cast, 6), "wr": job(4, ("Screenplay", "Writer")), "st": pick(d.get("production_companies") or [], 5)}


def trailer(d):
    """Beste trailer op YouTube als [id, taal], of [] als er geen is. Trailer gaat voor teaser, officieel voor niet-officieel,
    en dan Nederlands, Engels, zonder taal, oorspronkelijke taal. Bij gelijke stand de eerst geplaatste."""
    langs = ["nl", "en", None, "xx", d.get("original_language")]
    ok = [v for v in (d.get("videos") or {}).get("results", []) if v.get("site") == "YouTube" and v.get("type") in ("Trailer", "Teaser")
          and re.fullmatch(r"[\w-]{11}", v.get("key") or "") and (v.get("iso_639_1") or None) in langs]
    ok.sort(key=lambda v: (v["type"] != "Trailer", not v.get("official"), langs.index(v.get("iso_639_1") or None), v.get("published_at") or "9"))
    return [ok[0]["key"], ok[0].get("iso_639_1") or ""] if ok else []


def slim(d):
    """Bewaart alleen wat de catalogus nodig heeft; het volledige TMDB-antwoord is dertig keer zo groot."""
    if not d: return d
    o = {k: d.get(k) for k in ("id", "title", "original_title", "release_date", "runtime", "vote_average", "vote_count", "imdb_id", "poster_path")}
    o["overview"] = (d.get("overview") or "")[:200]
    # andere posters waaruit je op de filmpagina kunt kiezen: hoogstens 20, best beoordeelde eerst (volgorde van TMDB)
    if "posters" in d: o["posters"] = d["posters"]
    elif "images" in d: o["posters"] = [p["file_path"] for p in (d["images"] or {}).get("posters", []) if p.get("file_path") and p["file_path"] != d.get("poster_path")][:20]
    # land van herkomst als code van twee letters (US, JP); de app zet er de naam bij
    if "co" in d: o["co"] = d["co"]
    else: o["co"] = next(iter(d.get("origin_country") or [c.get("iso_3166_1") for c in d.get("production_countries") or []]), "") or ""
    # liggend filmbeeld zonder tekst voor het beginscherm: best beoordeelde eerst; leeg betekent: opgezocht en er is er geen
    if "bd" in d: o["bd"] = d["bd"]
    elif "images" in d: o["bd"] = next((b["file_path"] for b in (d["images"] or {}).get("backdrops", []) if b.get("file_path") and not b.get("iso_639_1") and (b.get("width") or 0) >= 1280), "")
    # Nederlandse beschrijving, als TMDB die heeft; leeg betekent: opgezocht en er is er geen
    if "nl" in d: o["nl"] = d["nl"]
    elif "translations" in d: o["nl"] = next(((x.get("data") or {}).get("overview") or "" for x in (d["translations"] or {}).get("translations", []) if x.get("iso_639_1") == "nl"), "")[:200]
    # favoriete makers op Mijn smaak; komt uit hetzelfde antwoord, dus zonder extra aanvraag
    if "mk" in d: o["mk"] = d["mk"]
    elif "production_companies" in d: o["mk"] = makers(d)
    if "yt" in d: o["yt"] = d["yt"]
    elif "videos" in d: o["yt"] = trailer(d)
    o["genres"] = [{"name": g["name"]} for g in d.get("genres", [])]
    o["credits"] = {"crew": [{"job": "Director", "name": c["name"]} for c in (d.get("credits") or {}).get("crew", []) if c.get("job") == "Director"][:2]}
    o["keywords"] = {"keywords": [{"name": k["name"]} for k in (d.get("keywords") or {}).get("keywords", [])[:14]]}
    o["recommendations"] = {"results": [{"id": r["id"]} for r in (d.get("recommendations") or {}).get("results", [])[:10]]}
    return o


cache["tmdb"] = {k: slim(v) for k, v in cache["tmdb"].items()}
P92_P = os.path.join(HERE, "posters92.json")
p92 = json.load(open(P92_P)) if os.path.exists(P92_P) else {}


def save_cache():
    # eerst naar een tijdelijk bestand, zodat afbreken je cache niet beschadigt
    json.dump(cache, open(CACHE_P + ".tmp", "w")); os.replace(CACHE_P + ".tmp", CACHE_P)


def rd(n):
    p = os.path.join(HERE, n)
    return list(csv.DictReader(open(p, newline="", encoding="utf-8-sig"))) if os.path.exists(p) else []


def http_json(url, tries=4):
    for i in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=25) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code == 429: time.sleep(2 + i * 2); continue
            if e.code in (401, 403): raise
            return None
        except Exception:
            time.sleep(1 + i)
    return None


def tmdb(path, **p):
    p["api_key"] = TMDB
    try:
        return http_json(f"https://api.themoviedb.org/3/{path}?" + urllib.parse.urlencode(p))
    except urllib.error.HTTPError as e:
        print(f"TMDB weigert de aanvraag (fout {e.code}). Controleer de TMDB-sleutel in keys.json."); os._exit(1)

if not tmdb("configuration"):
    sys.exit("TMDB is niet bereikbaar. Controleer je internetverbinding en probeer het opnieuw. Er is niets gewijzigd.")


# 1. Welke films horen in de catalogus?
ids = {int(k) for k, v in cache["tmdb"].items() if v}
print("Uit cache:", len(ids))
def page(args):
    kind, n = args
    d = tmdb(f"movie/{kind}", page=n, language="en-US")
    return [(m["id"], m.get("vote_count", 0)) for m in (d or {}).get("results", []) if not m.get("adult")]
jobs = [("top_rated", n) for n in range(1, 101)] + [("popular", n) for n in range(1, 26)]
with ThreadPoolExecutor(8) as ex:
    for res in ex.map(page, jobs):
        for i, vc in res:
            if vc >= 300: ids.add(i)
# populair deze week (TMDB trending) + nu in de bioscoop
trending, nowplaying = set(), set()
def tpage(args):
    kind, n, extra = args
    d = tmdb(kind, page=n, language="en-US", **extra)
    return [m["id"] for m in (d or {}).get("results", []) if not m.get("adult")]
with ThreadPoolExecutor(6) as ex:
    for res in ex.map(tpage, [("trending/movie/week", n, {}) for n in range(1, 6)]):
        trending.update(res)
    for res in ex.map(tpage, [("movie/now_playing", n, {"region": "NL"}) for n in range(1, 9)]):
        nowplaying.update(res)
# binnenkort in de bioscoop (Nederland): films die de komende ~9 maanden uitkomen
import datetime
_today = datetime.date.today()
UP_FROM, UP_TO = (_today + datetime.timedelta(days=1)).isoformat(), (_today + datetime.timedelta(days=270)).isoformat()
def upage(n):
    d = tmdb("discover/movie", page=n, language="en-US", region="NL", with_release_type="2|3", sort_by="popularity.desc",
             include_adult="false", **{"release_date.gte": UP_FROM, "release_date.lte": UP_TO})
    return [m["id"] for m in (d or {}).get("results", []) if not m.get("adult")]
up_ids = []
with ThreadPoolExecutor(6) as ex:
    for res in ex.map(upage, range(1, 7)):
        up_ids += [i for i in res if i not in up_ids]
last_up = cache.get("up", {})
def nl_date(i):
    """Geeft [eerstvolgende bioscoopdatum in Nederland, laatste eerdere bioscoopdatum of None]."""
    d = tmdb(f"movie/{i}/release_dates")
    if d is None:                                   # even geen antwoord: de vorige keer bekende datum blijft gelden
        e = last_up.get(str(i)); return e if e and e[0] >= UP_FROM else None
    for c in d.get("results", []):
        if c.get("iso_3166_1") == "NL":
            ds = [x["release_date"][:10] for x in c.get("release_dates", []) if x.get("type") in (2, 3) and x.get("release_date")]
            nxt, prev = [x for x in ds if x >= UP_FROM], [x for x in ds if x < UP_FROM]
            if nxt: return [min(nxt), max(prev) if prev else None]
def days(a, b): return (datetime.date.fromisoformat(b) - datetime.date.fromisoformat(a)).days
upcoming, prev_nl = {}, {}
with ThreadPoolExecutor(6) as ex:
    for i, e in zip(up_ids, ex.map(nl_date, up_ids)):
        if not e or (e[1] and i in nowplaying): continue      # draait nu al; een tweede datum maakt hem niet "binnenkort"
        upcoming[i], prev_nl[i] = e
cache["up"] = {str(i): [upcoming[i], prev_nl[i]] for i in upcoming}
def rerelease(i, released):
    """Heruitgave: draaide eerder in Nederland, of is minstens 3 jaar ouder dan de bioscoopdatum."""
    if prev_nl.get(i) and days(prev_nl[i], upcoming[i]) >= 60: return 1
    return int(bool(released) and days(released, upcoming[i]) >= 3 * 365)
print("Binnenkort in de bioscoop (NL):", len(upcoming))
ids |= trending | nowplaying | set(upcoming)
# extra lijsten: CSV-exports van Letterboxd-lijsten in extra-lists/
listflags = {}
ldir = os.path.join(HERE, "extra-lists")
for fn in sorted(os.listdir(ldir)) if os.path.isdir(ldir) else []:
    if not fn.endswith(".csv"): continue
    lname = fn[:-4]
    rows = [r for r in csv.DictReader(open(os.path.join(ldir, fn), newline="", encoding="utf-8")) if r.get("Name")]
    def find(r):
        k = f"{r['Name'].strip().lower()}|{r.get('Year','')}"
        if k in cache["match"] and cache["match"][k]: return cache["match"][k]
        for extra in ({"year": r.get("Year")}, {}):
            d = tmdb("search/movie", query=r["Name"], **extra)
            if d and d.get("results"):
                cache["match"][k] = d["results"][0]["id"]; return cache["match"][k]
    with ThreadPoolExecutor(6) as ex:
        for tid in ex.map(find, rows):
            if tid: ids.add(tid); listflags.setdefault(tid, []).append(lname)
    print("Lijst", lname, ":", len(rows), "films")
# films uit je eigen export die nog niet in de catalogus staan
def norm(t):
    import unicodedata
    t = "".join(c for c in unicodedata.normalize("NFD", (t or "").lower()) if not unicodedata.combining(c)).replace("&", "and")
    return re.sub(r"[^a-z0-9]+", " ", t).strip()
# Laatst gelogde films uit je openbare Letterboxd-feed (ongeveer de laatste 50 dagboekregels, geen watchlist)
LB_P = os.path.join(HERE, "letterboxd-recent.json")
lb = json.load(open(LB_P, encoding="utf-8")) if os.path.exists(LB_P) else {"user": "", "items": []}
_prof = rd("profile.csv")
# zonder CSV's (op GitHub) is mijn-profiel.json de basis
BASE_P = os.path.join(HERE, "mijn-profiel.json")
base = json.load(open(BASE_P, encoding="utf-8")) if not rd("watched.csv") and os.path.exists(BASE_P) else None
lb_user = (_prof[0].get("Username") if _prof else "") or (base or {}).get("user") or lb["user"]
def feed(user):
    req = urllib.request.Request(f"https://letterboxd.com/{urllib.parse.quote(user.lower())}/rss/", headers={"User-Agent": "Mozilla/5.0 (CineCue, persoonlijk gebruik)"})
    with urllib.request.urlopen(req, timeout=25) as r:
        root = ET.fromstring(r.read())
    out = []
    for it in root.iter("item"):
        v = {c.tag.split("}")[-1]: (c.text or "").strip() for c in it}
        if v.get("filmTitle") and v.get("watchedDate") and v.get("filmYear", "").isdigit():
            out.append([v["filmTitle"], int(v["filmYear"]), float(v["memberRating"]) if v.get("memberRating") else None, v["watchedDate"], int(v["movieId"]) if v.get("movieId", "").isdigit() else None])
    return out
if lb_user:
    try:
        fresh = feed(lb_user)
        have = {(x[0], x[1], x[3]): x for x in lb["items"]} if lb["user"] == lb_user else {}
        new = sum((x[0], x[1], x[3]) not in have for x in fresh)
        have.update({(x[0], x[1], x[3]): x for x in fresh})
        lb = {"user": lb_user, "items": sorted(have.values(), key=lambda x: x[3], reverse=True)}
        json.dump(lb, open(LB_P, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
        print(f"Letterboxd: {len(fresh)} dagboekregels gelezen, {new} nieuw")
    except Exception as e:
        print(f"Letterboxd-feed niet gelezen ({type(e).__name__}); verder met je export")
own_rows = {}
for fn in ("watched.csv", "ratings.csv", "diary.csv", "watchlist.csv"):
    for r in rd(fn):
        if r.get("Name") and (r.get("Year") or "").isdigit(): own_rows[(r["Name"], int(r["Year"]))] = 1
for x in (base["w"] + base["wl"]) if base else []:
    if x[1]: own_rows[(x[0], x[1])] = 1
known = {}
for k, d in cache["tmdb"].items():
    if d:
        y = int((d.get("release_date") or "0")[:4] or 0)
        for t in (d.get("title"), d.get("original_title")):
            if norm(t): known.setdefault((norm(t), y), int(k))
own, alias = set(), {}
own_cache = cache.setdefault("own", {})
# kijkdatum per titel: een film die 2 jaar of meer later uitkwam en toen nog niet bestond, is een serie met dezelfde naam (BEEF, The Penguin)
seen_on = {(x[0], x[1]): x[3] for x in (base["w"] if base else []) if len(x) > 3 and x[3]}
for fn in ("watched.csv", "ratings.csv", "diary.csv"):
    for r in rd(fn):
        d = r.get("Watched Date") or r.get("Date")
        if d and r.get("Name") and (r.get("Year") or "").isdigit(): seen_on[(r["Name"], int(r["Year"]))] = d
def too_late(key, film_year):
    d = seen_on.get(key)
    return bool(d) and film_year - key[1] >= 2 and int(d[:4]) < film_year
def find_own(key):
    name, y = key
    for dy in (0, 1, -1):
        if (norm(name), y + dy) in known: return key, known[(norm(name), y + dy)], False
    ck = f"{name}|{y}"
    if ck not in own_cache:
        d = tmdb("search/movie", query=name, language="en-US")
        if d is None: return key, None, False
        hit = None
        for m in d.get("results", []):
            my = int((m.get("release_date") or "0")[:4] or 0)
            if too_late(key, my): continue
            same = norm(name) in (norm(m.get("title")), norm(m.get("original_title")))
            close = difflib.SequenceMatcher(None, norm(name), norm(m.get("title"))).ratio() >= 0.85   # Colours/Colors
            if (same and abs(my - y) <= 2) or (close and abs(my - y) <= 1): hit = m["id"]; break
        own_cache[ck] = hit          # series en onvindbare titels worden onthouden als None
    hit = own_cache[ck]                # ook een eerder bewaarde koppeling kan zo'n serie zijn
    if hit and too_late(key, int(((cache["tmdb"].get(str(hit)) or {}).get("release_date") or "0")[:4] or 0)): hit = None
    return key, hit, True
with ThreadPoolExecutor(6) as ex:
    for (name, y), tid, searched in ex.map(find_own, list(own_rows)):
        if tid:
            own.add(tid); ids.add(tid)
            if searched: alias.setdefault(tid, []).append([name, y])
for t, y, _r, _d, tid in lb["items"]:
    if tid: own.add(tid); ids.add(tid); alias.setdefault(tid, []).append([t, y])
print("Jouw eigen films herkend:", len(own), "van", len(own_rows))
print("Catalogus-grootte:", len(ids), "| populair deze week:", len(trending), "| in de bioscoop (NL):", len(nowplaying))

# 2. Details
def detail(i):
    d = tmdb(f"movie/{i}", append_to_response="credits,keywords,recommendations,images,translations,videos", language="en-US", include_image_language="en,null",
             include_video_language="nl,en,null,fr,de,es,it,pt,ja,ko,zh,cn,da,sv,no,hi")
    if d:
        old = cache["tmdb"].get(str(i)) or {}
        if old.get("poster_path") != d.get("poster_path"): p92.pop(str(i), None)
        cache["tmdb"][str(i)] = slim(d); tt[str(i)] = time.time()
tt = cache.setdefault("tt", {})
YEAR_AGO = (_today - datetime.timedelta(days=365)).isoformat()
def is_recent(i):
    # films die nu of binnenkort draaien blijven ook vers als ze elders al langer uit zijn
    return i in upcoming or i in nowplaying or ((cache["tmdb"].get(str(i)) or {}).get("release_date") or "9999") >= YEAR_AGO
# nieuwe films krijgen wekelijks verse gegevens: rating, speelduur en poster veranderen daar nog
NEEDED = ("posters", "bd", "nl", "mk", "yt", "co")       # ontbreekt er een, dan is de film bewaard door een oudere versie van dit script
def stale(i):
    d, age = cache["tmdb"].get(str(i)), time.time() - tt.get(str(i), 0)
    # oudere films eens per 3 tot 4 maanden, verspreid: trailers verdwijnen soms van YouTube
    return not d or any(k not in d for k in NEEDED) or age > (7 if is_recent(i) else 90 + i % 30) * 86400
todo = [i for i in ids if stale(i)]
print("Details ophalen:", len(todo))
with ThreadPoolExecutor(8) as ex:
    list(ex.map(detail, todo))
save_cache()

# 3. OMDb (IMDb + awards), populairste eerst
need = [i for i in ids if cache["tmdb"].get(str(i)) and cache["tmdb"][str(i)].get("imdb_id")
        and cache["tmdb"][str(i)]["imdb_id"] not in cache["omdb"]]
# jouw eigen films eerst, daarna op bekendheid
need.sort(key=lambda i: (i not in own, -(cache["tmdb"][str(i)].get("vote_count") or 0)))
ot = cache.setdefault("ot", {})
def omdb_old(i):
    iid = (cache["tmdb"].get(str(i)) or {}).get("imdb_id"); o = cache["omdb"].get(iid or "")
    return bool(o) and (is_recent(i) or o.get("imdbRating") in (None, "N/A")) and time.time() - ot.get(iid, 0) > 14 * 86400
need = ([i for i in ids if omdb_old(i)][:150] + need)[:OMDB_MAX]
print("OMDb ophalen:", len(need), "(rest volgende run)")
blocked = False
def omdb(i):
    global blocked
    if blocked: return
    iid = cache["tmdb"][str(i)]["imdb_id"]
    try:
        d = http_json(f"https://www.omdbapi.com/?apikey={OMDB}&i={iid}")
    except urllib.error.HTTPError:      # OMDb geeft 401 als de daglimiet bereikt is
        blocked = True; return
    if d and d.get("Error") and "limit" in d["Error"].lower():
        blocked = True; return
    if d and d.get("Response") != "False": cache["omdb"][iid] = d; ot[iid] = time.time()
    elif d and iid not in cache["omdb"]: cache["omdb"][iid] = d; ot[iid] = time.time()
try:
    with ThreadPoolExecutor(3) as ex:
        list(ex.map(omdb, need))
finally:
    save_cache()
if blocked: print("OMDb-daglimiet bereikt; draai morgen opnieuw.")

# 3b. Streaming in Nederland (TMDB watch/providers, bron: JustWatch). Max. 7 dagen oud.
prov = cache.setdefault("prov", {})
_now = time.time()
def getprov(i):
    e = prov.get(str(i))
    if e and _now - e["t"] < 7 * 86400: return
    d = tmdb(f"movie/{i}/watch/providers")
    if d is None: return
    r = (d.get("results") or {}).get("NL") or {}
    prov[str(i)] = {"t": _now, "d": {k: [p["provider_name"] for p in r.get(k, [])] for k in ("flatrate", "rent", "buy", "ads", "free")}}
print("Streaming-info ophalen ...")
with ThreadPoolExecutor(8) as ex:
    list(ex.map(getprov, [i for i in ids if cache["tmdb"].get(str(i))]))
save_cache()

# 3c. Logo's van streamingdiensten
used = set()
for e in prov.values():
    for k in ("flatrate", "rent", "buy", "ads", "free"): used.update(e["d"].get(k, []))
pl = tmdb("watch/providers/movie", watch_region="NL", language="en-US") or {}
logos = {}
def getlogo(r):
    if r["provider_name"] not in used or not r.get("logo_path"): return
    ext = r["logo_path"].rsplit(".", 1)[-1].lower()
    for _ in range(3):
        try:
            with urllib.request.urlopen("https://image.tmdb.org/t/p/w92" + r["logo_path"], timeout=20) as resp:
                logos[r["provider_name"]] = f"data:image/{'png' if ext == 'png' else 'jpeg'};base64," + base64.b64encode(resp.read()).decode(); return
        except Exception: pass
with ThreadPoolExecutor(6) as ex:
    list(ex.map(getlogo, pl.get("results", [])))
print("Logo's:", len(logos), "van", len(used), "diensten")

# 4. Posters (w92)
def poster(i):
    path = cache["tmdb"][str(i)].get("poster_path")
    if not path or str(i) in p92: return
    for _ in range(3):
        try:
            with urllib.request.urlopen("https://image.tmdb.org/t/p/w92" + path, timeout=20) as r:
                p92[str(i)] = "data:image/jpeg;base64," + base64.b64encode(r.read()).decode(); return
        except Exception: pass
if not ONLINE:
    print("Posters ophalen ...")
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(poster, [i for i in ids if cache["tmdb"].get(str(i))]))
    json.dump(p92, open(P92_P, "w"), separators=(",", ":"))

# 5. Schrijf catalogus
def awards(t):
    o = {"os": 0, "on": 0, "wn": 0, "nm": 0}
    if not t or t == "N/A": return o
    for key, rx in (("os", r"Won (\d+) Oscars?"), ("on", r"Nominated for (\d+) Oscars?"), ("wn", r"(\d+) wins?"), ("nm", r"(\d+) nominations?")):
        m = re.search(rx, t); o[key] = int(m.group(1)) if m else 0
    return o
order = sorted([i for i in ids if cache["tmdb"].get(str(i))], key=lambda i: -(cache["tmdb"][str(i)].get("vote_count") or 0))
films, chunks, options = [], [], [{} for _ in range(100)]
CH = 400
for n, i in enumerate(order):
    d = cache["tmdb"][str(i)]
    o = cache["omdb"].get(d.get("imdb_id") or "") or {}
    rating = o.get("imdbRating")
    crew = (d.get("credits") or {}).get("crew", [])
    f = {"id": i, "t": d.get("title"), "o": d.get("original_title"),
         "y": int((d.get("release_date") or "0")[:4] or 0) or None, "rt": d.get("runtime"),
         "g": [g["name"] for g in d.get("genres", [])], "d": [c["name"] for c in crew if c.get("job") == "Director"][:2],
         "k": [k["name"].lower() for k in (d.get("keywords") or {}).get("keywords", [])[:14]],
         "tm": round(d.get("vote_average") or 0, 1), "im": float(rating) if rating and rating != "N/A" else None,
         "iv": o.get("imdbVotes"), "ii": d.get("imdb_id"), "ov": (d.get("overview") or "")[:200],
         "rc": [r["id"] for r in (d.get("recommendations") or {}).get("results", [])[:10]], "pc": n // CH,
         "pp": d.get("poster_path"), "tv": d.get("vote_count") or 0}
    if d.get("posters"): f["pn"] = len(d["posters"]); options[i % 100][i] = d["posters"]
    if d.get("bd"): f["bd"] = d["bd"]
    if d.get("co"): f["co"] = d["co"]
    if d.get("yt"):                              # trailer op YouTube; yl alleen als die niet Engels is
        f["yt"] = d["yt"][0]
        if d["yt"][1] not in ("en", ""): f["yl"] = d["yt"][1]
    if i in alias: f["al"] = alias[i]
    if i in trending: f["tr"] = 1
    if i in nowplaying: f["np"] = 1
    released = d.get("release_date") or ""
    if i in upcoming: f["up"] = upcoming[i]; f["re"] = rerelease(i, released)
    elif released >= YEAR_AGO: f["rd"] = released     # wereldwijde datum; zo weet de app of een film al uit is
    if i in listflags: f["ls"] = listflags[i]
    f.update(awards(o.get("Awards")))
    pv = (prov.get(str(i)) or {}).get("d") or {}
    pvo = {k: v for k, v in (("f", pv.get("flatrate")), ("r", pv.get("rent")), ("b", pv.get("buy")), ("a", (pv.get("ads") or []) + (pv.get("free") or []))) if v}
    if pvo: f["pv"] = pvo
    ms = o.get("Metascore")
    if ms and ms != "N/A" and ms.isdigit(): f["mc"] = int(ms)
    for rr in o.get("Ratings", []):
        if rr.get("Source") == "Rotten Tomatoes" and rr.get("Value", "").endswith("%"): f["rtm"] = int(rr["Value"][:-1])
    films.append(f)
    if str(i) in p92:
        while len(chunks) <= n // CH: chunks.append({})
        chunks[n // CH][str(i)] = p92[str(i)]
from collections import Counter
_pc = Counter(n for f in films for n in (f.get("pv") or {}).get("f", []))
json.dump({"gen": time.strftime("%Y-%m-%d"), "providers": [n for n, _ in _pc.most_common(30)], "logos": logos, "films": films}, open(os.path.join(HERE, "catalog.json"), "w"), ensure_ascii=False, separators=(",", ":"))
for k, c in enumerate(chunks):
    json.dump(c, open(os.path.join(HERE, f"catalog-posters-{k}.json"), "w"), separators=(",", ":"))

# 6. demo.json: jouw eigen Letterboxd-data als voorbeeldprofiel
# [titel, jaar, cijfer, datum, 1 als de datum een echte kijkdatum uit het dagboek is]
w = {}
def ent(r): return w.setdefault((r["Name"], r["Year"]), [r["Name"], int(r["Year"] or 0), None, None, 0])
for r in rd("watched.csv"): ent(r)[3] = r["Date"]
for r in rd("ratings.csv"):
    e = ent(r); e[2] = float(r["Rating"]) if r["Rating"] else None; e[3] = e[3] or r["Date"]
for r in rd("diary.csv"):
    e = ent(r); dt = r.get("Watched Date") or r["Date"]
    if dt and (not e[4] or dt > e[3]): e[3], e[4] = dt, 1
    if e[2] is None and r.get("Rating"): e[2] = float(r["Rating"])
for x in (base["w"] if base else []): w[(x[0], str(x[1]))] = list(x) + [0] * (5 - len(x))
seen_on = {}
for t, y, rt, dt, _id in lb["items"]:
    e = w.setdefault((t, str(y)), [t, y, None, None, 0])
    if not e[4] or dt >= e[3]:
        e[3], e[4] = dt, 1
        if rt is not None: e[2] = rt
    seen_on[(t, y)] = max(dt, seen_on.get((t, y), ""))
wl = [[r["Name"], int(r["Year"] or 0), r["Date"]] for r in rd("watchlist.csv")] or (list(base["wl"]) if base else [])
wl = [x for x in wl if seen_on.get((x[0], x[1]), "") < x[2]]      # na het loggen gaat een film van je watchlist af
# top vier van het Letterboxd-profiel; uit profile.csv gaan verder geen gegevens mee (daar staan ook naam en e-mailadres in)
uris = {(r.get("Letterboxd URI") or "").strip(): [r["Name"], int(r["Year"])] for fn in ("watchlist.csv", "ratings.csv", "watched.csv") for r in rd(fn) if r.get("Name") and (r.get("Year") or "").isdigit()}
fav = [uris[u.strip()] for u in ((_prof[0].get("Favorite Films") or "") if _prof else "").split(",") if u.strip() in uris][:4] if _prof else (base or {}).get("fav", [])
json.dump({"user": lb_user, "w": list(w.values()), "wl": wl, "fav": fav}, open(os.path.join(HERE, "demo.json"), "w"), ensure_ascii=False, separators=(",", ":"))
# makers.json: apart bestand dat Mijn smaak pas ophaalt als je die opent, zodat de app niet trager start
# {"p": [namen], "f": {film-id: [componist, camera, acteurs, scenario, studio's]}}, met nummers die naar "p" wijzen
MK = ("cp", "dp", "ac", "wr", "st")
mk_names, mk_idx, mk_films = [], {}, {}
for i in order:
    m = cache["tmdb"][str(i)].get("mk")
    if not m or not any(m.values()): continue
    row = []
    for k in MK:
        ns = []
        for pid, name in m.get(k, []):
            key = (k == "st", pid)      # studio's en personen hebben elk hun eigen nummering
            if key not in mk_idx: mk_idx[key] = len(mk_names); mk_names.append(name)
            ns.append(mk_idx[key])
        row.append(ns)
    mk_films[i] = row
json.dump({"p": mk_names, "f": mk_films}, open(os.path.join(HERE, "makers.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
print(f"Makers: {len(mk_films)} van {len(films)} films, {len(mk_names)} namen")
tot = len(films); withim = sum(1 for f in films if f["im"])
print(f"Trailers: {sum(1 for f in films if f.get('yt'))} van {tot} films")
print(f"Klaar: {tot} films, {withim} met IMDb-rating, {len(chunks)} posterblokken.")
site = os.path.join(HERE, "filmkeuze-site")
if os.path.isdir(site):
    shutil.copy(os.path.join(HERE, "catalog.json"), os.path.join(site, "catalog.json"))
    shutil.copy(os.path.join(HERE, "makers.json"), os.path.join(site, "makers.json"))
    json.dump({i: cache["tmdb"][str(i)]["nl"] for i in order if cache["tmdb"][str(i)].get("nl")}, open(os.path.join(site, "beschrijvingen-nl.json"), "w"), ensure_ascii=False, separators=(",", ":"))
    for k, o in enumerate(options): json.dump(o, open(os.path.join(site, f"posterkeuze-{k}.json"), "w"), separators=(",", ":"))
    if lb_user:
        slug = re.sub(r"[^a-z0-9_]", "", lb_user.lower())
        shutil.copy(os.path.join(HERE, "demo.json"), os.path.join(site, f"profiel-{slug}.json"))
    if lb["items"]: shutil.copy(LB_P, os.path.join(site, "letterboxd-recent.json"))
    print("De map filmkeuze-site is bijgewerkt. Sleep die map opnieuw naar je host om de site te verversen.")
