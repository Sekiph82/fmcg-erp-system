# /health every 100 ms on 4 separate connections; logs latencies > 1 s with wall-clock time
import sys, time, threading, http.client, json
END = time.time() + int(sys.argv[2]); out = []
def run(i):
    while time.time() < END:
        c = http.client.HTTPConnection("127.0.0.1", 8252, timeout=60); t0 = time.time()
        try: c.request("GET", "/health"); c.getresponse().read(); st = "ok"
        except Exception as e: st = type(e).__name__
        dt = time.time() - t0
        if dt > 1: out.append((time.strftime("%H:%M:%S", time.localtime(t0)), round(t0, 2), round(dt, 2), i, st))
        c.close(); time.sleep(0.1)
ts = [threading.Thread(target=run, args=(i,)) for i in range(4)]; [t.start() for t in ts]; [t.join() for t in ts]
json.dump(out, open(sys.argv[1], "w")); print(len(out), "health probes over 1 s"); [print(o) for o in sorted(out)[:40]]
