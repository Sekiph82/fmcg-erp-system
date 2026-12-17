"""Stress: cancel the budget heartbeat at random points, then settle the same reservation (what execute_job does)."""
import asyncio
import random
import sys
import time
import uuid
from decimal import Decimal

STATE = {"i": -1, "step": "start", "t": time.monotonic()}


def mark(i, step):
    STATE.update(i=i, step=step, t=time.monotonic())


async def watchdog():
    while True:
        await asyncio.sleep(5)
        if time.monotonic() - STATE["t"] > 20:
            print(f"STUCK at iteration {STATE['i']} step {STATE['step']}", flush=True)
            for t in asyncio.all_tasks():
                t.print_stack(limit=12, file=sys.stdout)
            sys.stdout.flush()
            STATE["t"] = time.monotonic() + 10 ** 6


async def main(n: int) -> int:
    from app.services import agent_budget as bud
    from app.services import agent_service as ags
    bud.HEARTBEAT_SECONDS = 0.0
    asyncio.create_task(watchdog())
    caps = {"company": 10 ** 6, "user": 10 ** 6, "agent": 10 ** 6}
    for i in range(n):
        mark(i, "reserve")
        r = await bud.reserve(agent_id=uuid.uuid4(), user_id=uuid.uuid4(), est_cost=Decimal("0.01"), est_tokens=1, caps=caps,
                              key=f"hb-stress-{i}-{uuid.uuid4().hex[:6]}", lease_s=60)
        beat = asyncio.create_task(ags._heartbeat(r.id))
        await asyncio.sleep(random.uniform(0, 0.02))
        mark(i, "cancel+settle")
        beat.cancel()
        await bud.settle(r.id, "SETTLED", "stress")
        if i % 25 == 0:
            print(f"progress {i}", flush=True)
    print(f"OK: {n} iterations, no hang", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(int(sys.argv[1]))))
