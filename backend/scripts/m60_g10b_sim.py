"""Local multi-merchant Daraja simulator for the dealer M-Pesa browser check (M60.G10b). usage: python scripts/m60_g10b_sim.py <port>
Merchants (synthetic): dealer X Paybill 600111. Control endpoints: see tests/provider_sim/daraja_dealer_app.py."""
import sys

import uvicorn

from tests.provider_sim.daraja_dealer_app import make_app

MERCHANTS = {"600111": {"consumer_key": "dx-consumer-key", "consumer_secret": "dx-consumer-secret", "passkey": "dx-passkey-sim"}}

if __name__ == "__main__":
    uvicorn.run(make_app(MERCHANTS), host="127.0.0.1", port=int(sys.argv[1]))
