// Rekenregels voor Mijn smaak: favoriete makers. Alleen rekenen, geen weergave.
// films: [{ c: film uit catalog.json, r: cijfer 0,5 t/m 5 of null }]   makers: inhoud van makers.json
const SMAAK = (() => {
  const KIND = { composers: 0, cinematographers: 1, actors: 2, writers: 3, studios: 4 };
  const MIN_MAKER = 3;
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
  return { favorites };
})();
if (typeof module !== "undefined") module.exports = SMAAK;
