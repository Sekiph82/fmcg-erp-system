// Base map for every CONNECT map (M60.S01.T010; owner 2026-12-16: free and self-hosted). Protomaps vector tiles from ONE PMTiles file on our own
// server (default /maps/kenya.pmtiles on the CONNECT proxy, see docs/MAP_TILES.md), drawn in the browser by protomaps-leaflet. No account, no key,
// no usage limit. VITE_MAP_PMTILES changes the address; VITE_MAP_TILES names a raster tile server the operator chooses as a fallback. Nothing
// is ever fetched from a third-party tile host by default: with no file and no fallback the map shows the markers on a plain background.
import L from "leaflet";
import { leafletLayer } from "protomaps-leaflet";
import { BASE_URL } from "./matrix";

export const PMTILES_URL = (import.meta.env.VITE_MAP_PMTILES as string | undefined) ?? `${BASE_URL}/maps/kenya.pmtiles`;
export const RASTER_TILES = (import.meta.env.VITE_MAP_TILES as string | undefined) ?? "";
export type BaseMap = "pmtiles" | "raster" | "none";
const ATTRIBUTION = '<a href="https://protomaps.com">Protomaps</a> &copy; <a href="https://openstreetmap.org/copyright">OpenStreetMap</a> contributors';

const checked = new Map<string, Promise<boolean>>();
/** True when the address serves a PMTiles file (starts with "PMTiles"); reads only its first bytes and never the whole file. */
export function pmtilesAvailable(url: string): Promise<boolean> {
  let p = checked.get(url);
  if (!p) {
    p = (async () => {
      try {
        const ctl = new AbortController();
        const r = await fetch(url, { headers: { Range: "bytes=0-6" }, signal: ctl.signal });
        if (!r.ok || !r.body) { ctl.abort(); return false; }
        const { value } = await r.body.getReader().read();
        ctl.abort();   // a server that ignored the Range header must not send the whole file
        return !!value && new TextDecoder().decode(value.slice(0, 7)) === "PMTiles";
      } catch { return false; }
    })();
    checked.set(url, p);
    p.then((ok) => { if (!ok) setTimeout(() => checked.delete(url), 60_000); });   // look again a minute later (the file may be installed meanwhile)
  }
  return p;
}

export async function addBaseMap(map: L.Map, url: string = PMTILES_URL): Promise<BaseMap> {
  if (await pmtilesAvailable(url)) {
    leafletLayer({ url, flavor: "light", attribution: ATTRIBUTION }).addTo(map);
    return "pmtiles";
  }
  if (RASTER_TILES) {
    L.tileLayer(RASTER_TILES, { maxZoom: 19, attribution: "&copy; OpenStreetMap contributors" }).addTo(map);
    return "raster";
  }
  return "none";
}
