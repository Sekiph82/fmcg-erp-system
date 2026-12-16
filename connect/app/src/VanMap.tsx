// Live map of POVU street-sales vans for customers (owner 2026-12-07). The ERP gives on-duty vans that reported in the last
// 15 minutes, van code and position only; the map refreshes itself. Base map: our own PMTiles file (baseMap.ts), none when it is not installed.
import { useEffect, useRef, useState } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { BASE_URL, getClient } from "./matrix";
import { addBaseMap, type BaseMap } from "./baseMap";
import { t, useLang } from "./i18n";

type Van = { van_code: string; lat: number; lng: number; last_seen_at: string };
const NAIROBI: L.LatLngExpression = [-1.2921, 36.8219];

export default function VanMap() {
  useLang();
  const box = useRef<HTMLDivElement>(null);
  const layer = useRef<L.LayerGroup>(undefined);
  const [vans, setVans] = useState<Van[]>();
  const [err, setErr] = useState(false);
  const [base, setBase] = useState<BaseMap>();

  useEffect(() => {
    let gone = false;
    const m = L.map(box.current!, { center: NAIROBI, zoom: 11 });
    addBaseMap(m).then((b) => { if (!gone) setBase(b); });
    layer.current = L.layerGroup().addTo(m);
    let timer: ReturnType<typeof setTimeout>, first = true;
    const load = async () => {
      let wait = 30;
      try {
        const r = await fetch(`${BASE_URL}/erp-api/api/v1/portal-self/vans/live`, { headers: { Authorization: `Bearer ${getClient()!.getAccessToken()}` } });
        if (!r.ok) throw new Error(String(r.status));
        const j = await r.json() as { refresh_seconds: number; vans: Van[] };
        if (gone) return;
        wait = j.refresh_seconds; setVans(j.vans); setErr(false);
        layer.current!.clearLayers();
        for (const v of j.vans) {
          L.circleMarker([v.lat, v.lng], { radius: 9, color: "#fff", weight: 2, fillColor: "#0b6e4f", fillOpacity: 1 })
            .bindTooltip(v.van_code, { permanent: true, direction: "top", offset: [0, -8] }).addTo(layer.current!);
        }
        if (first && j.vans.length) m.fitBounds(L.latLngBounds(j.vans.map((v) => [v.lat, v.lng])), { maxZoom: 14, padding: [30, 30] });
        first = false;
      } catch { if (!gone) setErr(true); }
      if (!gone) timer = setTimeout(load, wait * 1000);
    };
    load();
    return () => { gone = true; clearTimeout(timer); m.remove(); };
  }, []);

  return (
    <section className="van-map">
      <p className="van-map-note" role="status">
        {err ? t("vans.failed") : vans === undefined ? t("chats.loading") : vans.length === 0 ? t("vans.none") : `${t("vans.live")}: ${vans.length}`}
        {base === "none" && ` ${t("map.noTiles")}`}
      </p>
      <div ref={box} className="van-map-box" aria-label={t("vans.map")} />
    </section>
  );
}
