// The dealer's own shops on the base map (M60.S01.T010, G10 territory). Only shops with a saved position are drawn; the list below stays
// the source of truth. Without the base-map file the markers still show, on a plain background.
import { useEffect, useRef, useState } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { addBaseMap, type BaseMap } from "./baseMap";
import { t, useLang } from "./i18n";

export type Pin = { id: string; lat: number; lng: number; label: string };
const NAIROBI: L.LatLngExpression = [-1.2921, 36.8219];

export default function ShopsMap({ pins }: { pins: Pin[] }) {
  useLang();
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map>(undefined);
  const layer = useRef<L.LayerGroup>(undefined);
  const [base, setBase] = useState<BaseMap>();
  useEffect(() => {
    const m = L.map(box.current!, { center: NAIROBI, zoom: 11 });
    map.current = m;
    layer.current = L.layerGroup().addTo(m);
    let gone = false;
    addBaseMap(m).then((b) => { if (!gone) setBase(b); });
    return () => { gone = true; m.remove(); };
  }, []);
  useEffect(() => {
    if (!layer.current || !map.current) return;
    layer.current.clearLayers();
    for (const p of pins) {
      L.circleMarker([p.lat, p.lng], { radius: 8, color: "#fff", weight: 2, fillColor: "#0b6e4f", fillOpacity: 1 }).bindTooltip(p.label, { direction: "top", offset: [0, -6] }).addTo(layer.current);
    }
    if (pins.length) map.current.fitBounds(L.latLngBounds(pins.map((p) => [p.lat, p.lng] as [number, number])), { maxZoom: 15, padding: [30, 30] });
  }, [pins]);
  return (
    <section className="van-map">
      <p className="van-map-note" role="status">{pins.length === 0 ? t("dealer.noPositions") : base === "none" ? t("map.noTiles") : `${t("dealer.shopsMap")}: ${pins.length}`}</p>
      <div ref={box} className="van-map-box" role="group" aria-label={t("dealer.shopsMap")} />
    </section>
  );
}
