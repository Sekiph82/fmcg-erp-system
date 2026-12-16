# Base map for POVU CONNECT (Protomaps, self-hosted)

M60.S01.T010. CONNECT draws its maps (van map, delivery vehicle, the dealer's shops) with Leaflet and **protomaps-leaflet**. The base map is
ONE file, `kenya.pmtiles`, that we keep on our own server. There is no tile account, no API key and no usage limit, and no third-party tile
host is contacted by default.

## Where the file goes

| Place | Setting |
|---|---|
| CONNECT proxy (default) | put the file at `connect/.local/maps/kenya.pmtiles`; the proxy serves it at `/maps/kenya.pmtiles` with byte-range support (`connect/docker-compose.connect.yml` volume `./.local/maps:/srv/maps`) |
| Another address | build the app with `VITE_MAP_PMTILES=https://maps.example.com/kenya.pmtiles` |
| Raster fallback (optional) | build with `VITE_MAP_TILES=https://tiles.example.com/{z}/{x}/{y}.png`, a server YOU choose; used only when the PMTiles file is missing |

The app checks the first bytes of the file (`PMTiles`) before using it. **Without the file the maps still work**: markers are drawn on a plain
background and a one-line note says the base map is not installed.

## Making the Kenya file (one time, on a machine with internet)

1. Get the `pmtiles` command from https://github.com/protomaps/go-pmtiles/releases (one binary, no install).
2. Cut Kenya out of the current Protomaps daily planet build (the bounding box is Kenya with a small margin):

   ```
   pmtiles extract https://build.protomaps.com/<YYYYMMDD>.pmtiles kenya.pmtiles --bbox=33.9,-4.7,41.95,5.05 --maxzoom=14
   ```

   The download is only the tiles inside the box (the tool reads byte ranges), so it is a few hundred MB, not the whole planet.
   `--maxzoom=14` keeps street level; use 12 for a smaller file.
3. Copy `kenya.pmtiles` to the server (`connect/.local/maps/`). Refresh it every few months the same way; the app needs no change.

Data is OpenStreetMap (ODbL). The map shows the attribution "Protomaps © OpenStreetMap contributors".

## Test fixture

`connect/app/e2e/fixtures/synthetic-kenya.pmtiles` (11 KB) is a made-up rough Kenya outline with four town labels, produced by
`connect/scripts/make_synthetic_pmtiles.py`. It is for browser tests only and is not real map data.
