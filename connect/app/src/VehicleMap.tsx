// Where the delivery vehicle of this order is now (live position from the driver's phone; the ERP sends it only while the order is
// on the way, and only to this order's account). One marker, recentred when the position changes.
import { useEffect, useRef } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { addBaseMap } from "./baseMap";

export default function VehicleMap({ lat, lng, label }: { lat: number; lng: number; label: string }) {
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map>(undefined);
  const marker = useRef<L.CircleMarker>(undefined);
  useEffect(() => {
    const m = L.map(box.current!, { center: [lat, lng], zoom: 14 });
    addBaseMap(m);   // our own PMTiles file; the marker shows on a plain background when it is not installed
    marker.current = L.circleMarker([lat, lng], { radius: 9, color: "#fff", weight: 2, fillColor: "#0b6e4f", fillOpacity: 1 })
      .bindTooltip(label, { permanent: true, direction: "top", offset: [0, -8] }).addTo(m);
    map.current = m;
    return () => { m.remove(); };
  }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    marker.current?.setLatLng([lat, lng]);
    map.current?.panTo([lat, lng]);
  }, [lat, lng]);
  return <div ref={box} className="vehicle-map" role="group" aria-label={label} />;
}
