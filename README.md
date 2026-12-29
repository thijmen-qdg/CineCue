# CineCue

Kiest snel een film op basis van een Letterboxd-profiel. De site wordt elke nacht ververst door `.github/workflows/ververs.yml`.

- **Nu verversen:** tabblad Actions, "Ververs CineCue", Run workflow.
- **Nodig:** de geheimen `TMDB_KEY` en `OMDB_KEY` (Settings, Secrets and variables, Actions) en Pages met bron "GitHub Actions".
- **Watchlist bijwerken:** vervang `mijn-profiel.json` door de nieuwste `demo.json` van je Mac. De Letterboxd-feed bevat alleen dagboekfilms.

Filmgegevens en posters: TMDB. Streaming: JustWatch via TMDB. Ratings: OMDb. This product uses the TMDB API but is not endorsed or certified by TMDB.
