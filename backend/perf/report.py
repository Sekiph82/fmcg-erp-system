"""Render load_driver JSON results as Markdown: python perf/report.py run.json [run2.json ...] > report.md"""
import json, os, sys

for path in sys.argv[1:]:
    d = json.load(open(path))
    if d.get("kind") == "profile":   # perf/profile_driver.py capacity ramp
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from profile_report import render
        print(render(d, path.replace(chr(92), "/").rsplit("/", 1)[-1])); continue
    print(f"### {path.replace(chr(92), '/').rsplit('/', 1)[-1]}  ({d['started']}, host {d['host']['logical_cpus']} logical CPUs / {d['host']['ram_gb']} GB, heavy endpoints {'included' if d.get('include_heavy') else 'excluded'})\n")
    print("| phase | users | req | req/s | errors | backend CPU max | backend RSS max MB | host CPU max | host RAM max |\n|---|---|---|---|---|---|---|---|---|")
    for p in d["phases"]:
        r = p["resources"]
        print(f"| {p['phase']} | {p['users']} | {p['requests']} | {p['rps']} | {p['errors']} | {r['backend_cpu_pct_max']}% | {r['backend_rss_mb_max']} | {r['host_cpu_pct_max']}% | {r['host_ram_pct_max']}% |")
    for p in d["phases"]:
        print(f"\n**{p['phase']} ({p['users']} users)** per class, ms (budget p50/p95/p99 for this tier in brackets):\n")
        print("| class | n | err | p50 | p95 | p99 | budget | verdict |\n|---|---|---|---|---|---|---|---|")
        for c, v in p["classes"].items():
            b = "/".join(map(str, v["budget_ms"])) if v["budget_ms"] else "-"
            vd = v["verdict"]; ok = "-" if vd is None else ("PASS" if vd["pass"] else "FAIL " + ",".join(k for k, x in vd.items() if k != "pass" and not x))
            print(f"| {c} | {v['n']} | {v['errors']} ({v['error_rate']*100:.2f}%) | {v['p50']} | {v['p95']} | {v['p99']} | {b} | {ok} |")
        if p["error_breakdown"]:
            print(f"\nerror breakdown: `{json.dumps(dict(sorted(p['error_breakdown'].items(), key=lambda kv: -kv[1])[:6]))}`")
    print()
