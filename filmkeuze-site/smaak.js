// Rekenregels voor Mijn smaak: favoriete makers en de smaakzin. Alleen rekenen, geen weergave.
// films: [{ c: film uit catalog.json, r: cijfer 0,5 t/m 5 of null }]   makers: inhoud van makers.json
const SMAAK = (() => {
  const KIND = { composers: 0, cinematographers: 1, actors: 2, writers: 3, studios: 4 };
  const MIN_MAKER = 3, MIN_GROUP = 15, LIFT = 0.15;
  const avg = a => a.reduce((x, y) => x + y, 0) / a.length;
  const rank = (rated, namesOf, min) => {
    const m = new Map();
    rated.forEach(x => new Set(namesOf(x.c)).forEach(k => { if (!m.has(k)) m.set(k, []); m.get(k).push(x.r); }));
    return [...m].filter(([, rs]) => rs.length >= min).map(([key, rs]) => ({ key, a: avg(rs), k: rs.length }))
      .sort((a, b) => b.a - a.a || b.k - a.k || String(a.key).localeCompare(String(b.key)));
  };
  // Zelfde regel als bij regisseurs: hoogste gemiddelde, minstens 3 films met cijfer; bij gelijke stand wint wie vaker gezien is.
  // Geeft per soort [{ l: naam, a: gemiddelde, k: aantal films }], hoogstens n.
  function favorites(films, makers, n = 8) {
    const rated = films.filter(x => x.r != null), out = {};
    for (const [kind, i] of Object.entries(KIND))
      out[kind] = rank(rated, c => (makers.f[c.id] || [])[i] || [], MIN_MAKER).slice(0, n).map(({ key, a, k }) => ({ l: makers.p[key], a, k }));
    return out;
  }
  // Bouwstenen van de smaakzin. Een genre of decennium telt pas mee bij minstens 15 films met cijfer
  // en een gemiddelde dat minstens 0,15 ster boven je eigen gemiddelde ligt. Niets gevonden: leeg.
  function taste(films) {
    const rated = films.filter(x => x.r != null);
    if (rated.length < MIN_GROUP) return { avg: null, genres: [], decade: null, director: null };
    const all = avg(rated.map(x => x.r)), high = l => l.filter(x => x.a - all >= LIFT);
    const row = x => x && ({ l: x.key, a: x.a, k: x.k });
    return {
      avg: all,
      genres: high(rank(rated, c => c.g, MIN_GROUP)).slice(0, 2).map(row),
      decade: row(high(rank(rated, c => c.y ? [Math.floor(c.y / 10) * 10] : [], MIN_GROUP))[0]) || null,
      director: row(high(rank(rated, c => c.d, MIN_MAKER))[0]) || null
    };
  }
  // Eén zin, of "" als er niets duidelijk uitspringt. genreName vertaalt een TMDB-genre naar de gekozen taal.
  function sentence(t, lang = "nl", genreName = g => g) {
    const en = lang === "en", and = en ? " and " : " en ", parts = [];
    if (t.genres.length) parts.push(t.genres.map(g => genreName(g.l).toLowerCase()).join(and));
    if (t.decade) parts.push(en ? `films from the ${t.decade.l}s` : `films uit de jaren ${t.decade.l >= 1930 && t.decade.l < 2000 ? String(t.decade.l).slice(2) : t.decade.l}`);
    if (t.director) parts.push(en ? `director ${t.director.l}` : `regisseur ${t.director.l}`);
    if (!parts.length) return "";
    const list = parts.map(p => (en ? "to " : "naar ") + p);
    return (en ? "Your highest averages go " : "Je hoogste gemiddelden gaan ") + (list.length > 1 ? list.slice(0, -1).join(", ") + and + list[list.length - 1] : list[0]) + ".";
  }
  return { favorites, taste, sentence };
})();
if (typeof module !== "undefined") module.exports = SMAAK;
