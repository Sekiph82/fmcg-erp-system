"""Compare the schema of a database installed from empty with one upgraded step by step (same alembic head).

Usage: python schema_parity.py <container> <lineage_db> <fresh_db> [out.json]
Reads the catalog through `docker exec <container> psql` (disposable gate container only). Reports column types, server defaults,
nullability, CHECK constraints (by name: PostgreSQL deparses an equal CHECK differently when it was written by hand), unique keys
and plain indexes (by definition). Exit 1 when anything but the accepted unique-key shape difference is left.
"""
import json
import re
import subprocess
import sys

Q = """SELECT json_build_object(
 'cols',(SELECT json_agg(json_build_object('t',table_name,'c',column_name,'null',is_nullable,'def',column_default,'type',data_type))
         FROM information_schema.columns WHERE table_schema='public'),
 'cons',(SELECT json_agg(json_build_object('t',conrelid::regclass::text,'n',conname,'k',contype::text,'d',pg_get_constraintdef(oid)))
         FROM pg_constraint WHERE connamespace='public'::regnamespace AND contype IN ('c','u','x')),
 'idx',(SELECT json_agg(json_build_object('t',tablename,'n',indexname,'d',indexdef)) FROM pg_indexes i WHERE schemaname='public'
        AND NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conindid=(quote_ident(i.indexname))::regclass AND c.contype IN ('u','p','x'))))"""


def facts(container: str, db: str) -> dict:
    out = subprocess.run(["docker", "exec", "-i", container, "psql", "-U", "postgres", "-d", db, "-At"], input=Q, text=True,
                         capture_output=True, check=True, encoding="utf-8").stdout
    return json.loads(out)


def compare(lin: dict, fre: dict) -> dict:
    lc = {(r["t"], r["c"]): r for r in lin["cols"]}
    fc = {(r["t"], r["c"]): r for r in fre["cols"]}
    both = [k for k in lc if k in fc]
    idx = lambda x: {(r["t"], re.sub(r"INDEX \S+ ON", "INDEX ON", r["d"])) for r in x["idx"]}
    uniq = lambda x: {(r["t"], r["d"]) for r in x["cons"] if r["k"] == "u"}
    li, fi, lu, fu = idx(lin), idx(fre), uniq(lin), uniq(fre)
    # a unique key may be a constraint on one side and a unique index on the other
    as_idx = lambda s: {(t, d.replace("UNIQUE ", "")) for t, d in s}
    idx_u = lambda s: {(t, re.sub(r"^CREATE UNIQUE INDEX ON \S+ USING btree ", "", d)) for t, d in s if "UNIQUE" in d}
    lu_all, fu_all = as_idx(lu) | idx_u(li), as_idx(fu) | idx_u(fi)
    strip_co = lambda s: {(t, d.replace("(company_id, ", "(")) for t, d in s}
    shape_only = sorted(t for t, d in (lu_all ^ fu_all) if (t, d.replace("(company_id, ", "(")) in (strip_co(lu_all) & strip_co(fu_all)))
    ck = lambda x: {(r["t"], r["n"]) for r in x["cons"] if r["k"] == "c"}
    return {
        "columns_only_one_side": sorted(map(list, set(lc) ^ set(fc))),
        "type": sorted([*k, lc[k]["type"], fc[k]["type"]] for k in both if lc[k]["type"] != fc[k]["type"]),
        "default": sorted([*k, lc[k]["def"], fc[k]["def"]] for k in both if lc[k]["def"] != fc[k]["def"]),
        "nullable": sorted([*k, lc[k]["null"], fc[k]["null"]] for k in both if lc[k]["null"] != fc[k]["null"]),
        "check_only_lineage": sorted(map(list, ck(lin) - ck(fre))),
        "check_only_fresh": sorted(map(list, ck(fre) - ck(lin))),
        "plain_index_only_lineage": sorted(map(list, {x for x in li - fi if "UNIQUE" not in x[1]})),
        # 0088 indexes a foreign key column whose unique key it moved behind company_id: part of the accepted shape difference
        "plain_index_only_fresh": sorted(map(list, {x for x in fi - li if "UNIQUE" not in x[1] and x[0] not in shape_only})),
        "unique_only_lineage": sorted(map(list, {x for x in lu_all - fu_all if x[0] not in shape_only})),
        "unique_only_fresh": sorted(map(list, {x for x in fu_all - lu_all if x[0] not in shape_only})),
        "accepted_unique_shape_global_vs_per_company": sorted(set(shape_only)),
    }


if __name__ == "__main__":
    container, lineage, fresh = sys.argv[1:4]
    res = compare(facts(container, lineage), facts(container, fresh))
    res = {"lineage_db": lineage, "fresh_db": fresh, **res}
    text = json.dumps(res, indent=1)
    if len(sys.argv) > 4:
        open(sys.argv[4], "w", encoding="utf-8").write(text)
    left = {k: len(v) for k, v in res.items() if isinstance(v, list) and v and k != "accepted_unique_shape_global_vs_per_company"}
    print(json.dumps({k: len(v) if isinstance(v, list) else v for k, v in res.items()}))
    sys.exit(1 if left else 0)
