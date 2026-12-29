#!/usr/bin/env python3
"""Maakt dieptekaartjes voor het levende filmbeeld: wat staat vooraan, wat achteraan.

Eén klein webp-bestand per filmbeeld in filmkeuze-site/diepte/. Alleen wat nog ontbreekt wordt berekend,
en na het opgegeven aantal minuten stopt het script; de volgende nacht gaat het verder.
Gebruik: python3 diepte.py [minuten]

Model: Depth Anything V2 Small (Apache-2.0), zoals meegeleverd in het npm-pakket img-auto-parallax.
"""
import hashlib, io, json, os, re, sys, tarfile, tempfile, time, urllib.request
from concurrent.futures import ProcessPoolExecutor
try:
    import cv2, numpy as np, onnxruntime
except ImportError:      # zonder deze pakketten werken we alleen de lijst bij
    cv2 = None

HIER = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(HIER, "filmkeuze-site")
UIT = os.path.join(SITE, "diepte")
PAKKET = "https://registry.npmjs.org/img-auto-parallax/-/img-auto-parallax-0.3.3.tgz"
BESTAND = "package/models/depth-anything-v2-small-q4f16.onnx"
SHA = "eca72971aea64216d767c70c534160de53b5435b588d362bac6dbd5a73f9bf1e"
PAD = re.compile(r"^/[A-Za-z0-9]{10,40}\.jpg$")


def haal(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "CineCue"}), timeout=30).read()


def model():
    plek = os.path.join(tempfile.gettempdir(), "cinecue-diepte.onnx")
    if not os.path.exists(plek) or hashlib.sha256(open(plek, "rb").read()).hexdigest() != SHA:
        with tarfile.open(fileobj=io.BytesIO(haal(PAKKET)), mode="r:gz") as t:
            inhoud = t.extractfile(BESTAND).read()
        if hashlib.sha256(inhoud).hexdigest() != SHA:
            sys.exit("Het dieptemodel is niet het verwachte bestand.")
        open(plek, "wb").write(inhoud)
    return plek


def begin(plek):      # elk proces krijgt een eigen model op één kern; samen is dat veel sneller dan één model op alle kernen
    global sessie
    o = onnxruntime.SessionOptions()
    o.intra_op_num_threads = 1
    cv2.setNumThreads(1)
    sessie = onnxruntime.InferenceSession(plek, o)


def maak(p):
    try:
        d = diepte(sessie, haal("https://image.tmdb.org/t/p/w780" + p))
    except Exception as e:
        print("overgeslagen", p, e)
        return False
    if d:
        open(doel(p), "wb").write(d)
    return bool(d)


def beelden():
    """Alle filmbeelden die CineCue kan tonen, de bekendste films eerst."""
    films = json.load(open(os.path.join(SITE, "catalog.json")))["films"]
    films.sort(key=lambda f: (not f.get("tr"), -int(re.sub(r"\D", "", str(f.get("iv") or "")) or 0)))
    html = open(os.path.join(SITE, "index.html"), encoding="utf-8").read()
    m = re.search(r"const UITSNEDE = (\{.*?\});", html)
    eigen = [u[0] for u in json.loads(m.group(1)).values()] if m else []
    return [p for p in dict.fromkeys(eigen + [f.get("bd") or "" for f in films]) if PAD.match(p)]


def filter_langs_randen(beeld, p, r=2, e=.002):
    k = lambda x: cv2.boxFilter(x, -1, (2 * r + 1, 2 * r + 1))
    mi, mp = k(beeld), k(p)
    a = (k(beeld * p) - mi * mp) / (k(beeld * beeld) - mi * mi + e)
    return k(a) * beeld + k(mp - a * mi)


def diepte(sessie, ruw):
    im = cv2.imdecode(np.frombuffer(ruw, np.uint8), cv2.IMREAD_COLOR)
    h, w = im.shape[:2]
    s = (308 * 546 / (h * w)) ** .5
    maat = (max(14, round(w * s / 14) * 14), max(14, round(h * s / 14) * 14))
    x = cv2.resize(im, maat, interpolation=cv2.INTER_AREA)[:, :, ::-1].astype(np.float32) / 255
    x = ((x - [.485, .456, .406]) / [.229, .224, .225]).astype(np.float32).transpose(2, 0, 1)[None]
    d = sessie.run(None, {"pixel_values": x})[0][0].astype(np.float32)
    laag, hoog = np.percentile(d, [1, 99.5])
    if hoog - laag < 1e-3:
        return None
    d = np.clip((d - laag) / (hoog - laag), 0, 1)
    s = (640 * 360 / (h * w)) ** .5
    maat = (round(w * s), round(h * s))
    d = cv2.dilate(cv2.resize(d, maat, interpolation=cv2.INTER_CUBIC), np.ones((3, 3)))
    grijs = cv2.cvtColor(cv2.resize(im, maat, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY).astype(np.float32) / 255
    d = cv2.GaussianBlur(np.clip(filter_langs_randen(grijs, d), 0, 1), (0, 0), .8)
    return cv2.imencode(".webp", (d * 255).astype(np.uint8), [cv2.IMWRITE_WEBP_QUALITY, 70])[1].tobytes()


def doel(p):
    return os.path.join(UIT, p[1:8] + ".webp")


def lijst():
    namen = sorted(f[:7] for f in os.listdir(UIT) if f.endswith(".webp"))
    json.dump("".join(namen), open(os.path.join(UIT, "lijst.json"), "w"))
    return len(namen)


def main():
    stop = time.time() + 60 * float(sys.argv[1] if len(sys.argv) > 1 else 12)
    os.makedirs(UIT, exist_ok=True)
    print(lijst(), "dieptekaartjes")
    if not cv2:
        sys.exit("opencv, numpy of onnxruntime ontbreekt; geen nieuwe kaartjes.")
    nodig = [p for p in beelden() if not os.path.exists(doel(p))]
    print(len(nodig), "filmbeelden zonder diepte")
    if nodig:
        klaar = mis = 0
        with ProcessPoolExecutor(os.cpu_count(), initializer=begin, initargs=(model(),)) as ex:
            for i in range(0, len(nodig), 32):
                if time.time() > stop:
                    break
                for ok in ex.map(maak, nodig[i:i + 32]):
                    klaar, mis = klaar + ok, mis + (not ok)
        print(klaar, "gemaakt,", mis, "niet gelukt")
    print(lijst(), "dieptekaartjes in totaal")


if __name__ == "__main__":
    main()
