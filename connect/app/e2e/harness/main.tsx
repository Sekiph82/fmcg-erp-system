// Browser-check harness (M60.G10b): mounts the REAL CONNECT dealer / ordering / map screens without a Matrix session. The Matrix module is replaced
// by matrix-stub.ts (vite.config.ts) and the screens talk to the ERP through the harness server's /erp-api proxy with the portal cookie.
// Hash routes: #/dealer, #/orders, #/vans. Not part of the shipped app.
import { createRoot } from "react-dom/client";
import "@fontsource/inter/400.css";
import "@fontsource/inter/600.css";
import "@vector-im/compound-design-tokens/assets/web/css/compound-design-tokens.css";
import "@vector-im/compound-web/dist/style.css";
import "../../src/styles.css";
import Dealer from "../../src/Dealer";
import Orders from "../../src/Orders";
import VanMap from "../../src/VanMap";

const route = () => location.hash.replace(/^#\//, "") || "orders";
function App() {
  const r = route();
  return <main style={{ maxWidth: 480, margin: "0 auto" }}>{r === "dealer" ? <Dealer /> : r === "vans" ? <VanMap /> : <Orders />}</main>;
}
const root = createRoot(document.getElementById("root")!);
const draw = () => root.render(<App key={route()} />);
window.addEventListener("hashchange", draw);
draw();
