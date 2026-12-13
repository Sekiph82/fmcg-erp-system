"""Render perf/profile_driver.py JSON as Markdown: python perf/profile_report.py profile.json [...] > report.md
(perf/report.py hands profile results to this module as well)."""
import json, sys

CLASSES = ("list", "search", "warehouse", "dashboard", "report", "write")


def _cell(v):
    if v is None:
        return "-"
    vd = v["verdict"]
    mark = "ok" if vd["pass"] else "FAIL(" + ",".join(k for k, x in vd.items() if k != "pass" and not x) + ")"
    return f"{v['p95']} {mark}"


def _docker(r: dict) -> str:
    return " ".join(f"{k[7:]} {v['cpu_pct_max']}% ({v['mem_last']})" for k, v in r.items() if k.startswith("docker:")) or "-"


def render(d: dict, name: str = "") -> str:
    out = []
    h = d["host"]; c = d["config"]
    out.append(f"### {name}  ({d['started']}, code {str(d.get('code_sha'))[:8]}, tree_dirty {d.get('tree_dirty')}, driver host "
               f"{h['logical_cpus']} CPUs / {h['ram_gb']} GB)\n")
    out.append(f"mix {c['mix']}, think {c['think_s']} s, bell poll {c['poll_s']} s, {c['step_duration_s']} s per step after "
               f"{c['warmup_s']} s warm-up, budgets x{c['tier_mult']}\n")
    ff = d.get("first_failure")
    out.append(f"**max users within budget: {d.get('max_users_within_budget')}**"
               + (f"; first step outside budget: {ff['users']} users ({', '.join(ff['classes'])})" if ff else "; no step outside budget") + "\n")
    cls = [k for k in CLASSES if any(k in s["classes"] for s in d["steps"])]
    out.append("| users | field/factory/hq | req/s | screens/min | errors | " + " | ".join(f"{k} p95 ms" for k in cls)
               + " | verdict | host CPU max | backend CPU max | containers CPU max |")
    out.append("|" + "---|" * (9 + len(cls)))
    for s in d["steps"]:
        u = s["by_class_users"]; r = s["resources"]
        out.append(f"| {s['users']} | {u.get('field', 0)}/{u.get('factory', 0)}/{u.get('hq', 0)} | {s['rps']} | {s['screens_per_min']} | "
                   f"{s['errors']} of {s['requests']} | " + " | ".join(_cell(s["classes"].get(k)) for k in cls)
                   + f" | {'PASS' if s['pass'] else 'FAIL'} | {r['host_cpu_pct_max']}% | {r['backend_cpu_pct_max']}% | {_docker(r)} |")
    for s in d["steps"]:
        out.append(f"\n**{s['users']} users: per screen** (screen time = all calls of the screen in sequence, ms)\n")
        out.append("| class | screen | screens | with error | p50 | p95 | p99 | call statuses |\n|---|---|---|---|---|---|---|---|")
        for n, v in sorted(s["screens_detail"].items(), key=lambda kv: (kv[1]["klass"], kv[0])):
            out.append(f"| {v['klass']} | {v.get('screen', n)} | {v['screens']} | {v['screens_with_error']} | {v['p50']} | {v['p95']} | {v['p99']} | "
                       f"{json.dumps(v['call_statuses'])} |")
        if s["error_breakdown"]:
            out.append(f"\nerrors: `{json.dumps(dict(list(s['error_breakdown'].items())[:8]))}`")
        if s.get("tokens_reused"):
            out.append(f"\ntokens reused (more users than seeded): {s['tokens_reused']}")
    out.append(f"\nsuccessful writes (whole run): {json.dumps(d.get('writes_ok', {}))}\n")
    return "\n".join(out)


if __name__ == "__main__":
    for path in sys.argv[1:]:
        print(render(json.load(open(path)), path.replace(chr(92), "/").rsplit("/", 1)[-1]))
