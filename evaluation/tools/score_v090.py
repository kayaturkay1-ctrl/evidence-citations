"""Score the IJDAR 0.9.0 blind panels. Standard library only.

Commands:
  score MANIFEST RUN_DIR SEALED_MANIFEST_SHA256
  compat {pmc,ftn} PANEL_DIR RUN_DIR [--run-label LABEL] [--check OLD_REPORT]
  selftest

Reports are written to stdout. See the input contract following the source.
"""
import argparse
import hashlib
import json
import math
import random
import re
from collections import Counter, defaultdict
from pathlib import Path


OLD = ("native", "local", "combined", "nearest", "docling", "docling_local")
ARMS = OLD + ("tatr", "tatr_local")
RAW = {"tatr": "docling", "tatr_local": "docling_local"}

# Each pair below is (minuend, subtrahend).
SECONDARY = (
    ("combined", "native"),
    ("docling_local", "docling"),
    ("tatr_local", "tatr"),
    ("local", "native"),
    ("local", "tatr"),
)

# Historical reports use the opposite notation: a->b means b minus a.
OLD_PAIRS = (
    ("native", "combined"), ("docling", "docling_local"),
    ("local", "docling_local"), ("docling", "local"),
    ("combined", "docling_local"), ("nearest", "local"),
)

DESIGN = {
    "P1": ("work", 20261201),
    "P2": ("issuer_family", 20261202),
    "P3": ("journal", 20261203),
}
KINDS = ("same_row", "wrong_row")
TRUTH = ("definitely_false", "compatible_with_other_reference", "unresolved")
STRATA = (
    "all", "plain", "simple_plain", "identifiable_plain", "scoped",
    "ambiguous_plain", "vocabulary", "simple_plain_vocabulary", "collision",
    "label_repeats", "dot_leaders", "multirow_header", "rotated",
)
ROLES = {"row": "row_words", "leaf": "heading_words", "value": "value_words"}


def _settings(arm, baseline, grid_confirmation, rotated, nearest=False):
    return dict(arm=arm, no_certificates=True, formal_certificates=False, grid_confirmation=grid_confirmation,
                rotated_selection=rotated, nearest_rule=nearest, baseline=baseline, pymupdf="1.26.6")


# The effective replay settings each raw arm must record (ftn_replay_v090 log header; PROTOCOL section 2). The TATR
# arms are the raw Docling arms; the grid digest tells the providers apart.
SETTINGS = {
    "native": _settings("native", "native", False, False),
    "local": _settings("local", "local", True, True),
    "combined": _settings("combined", "combined", True, True),
    "nearest": _settings("nearest", "local", True, True, nearest=True),
    "docling": _settings("docling", "native", False, False),
    "docling_local": _settings("docling_local", "combined", True, True),
}


def need(ok, message):
    if not ok:
        raise ValueError(str(message))


def obj(pairs):
    """Reject duplicate object keys before the JSON decoder can discard them."""
    out = {}
    for k, v in pairs:
        need(k not in out, ("duplicate JSON key", k))
        out[k] = v
    return out


def load(path):
    return json.loads(Path(path).read_bytes(), object_pairs_hook=obj)


def norm(v):
    """Historical observed-text mismatch proxy."""
    return re.sub(r"[\s$€£,]", "", v or "").replace("−", "-").lower()


def box(b):
    return (
        isinstance(b, list) and len(b) == 4
        and all(type(x) in (float, int) and math.isfinite(x) for x in b)
        and b[0] <= b[2] and b[1] <= b[3]
    )


def inside(point, b):
    x, y = point
    return b[0] - 1 <= x <= b[2] + 1 and b[1] - 1 <= y <= b[3] + 1


def ids(xs, n):
    return (
        isinstance(xs, list)
        and all(type(i) is int and 0 <= i < n for i in xs)
        and len(xs) == len(set(xs))
    )


def check_ref(a, points, target):
    need(a["table_id"] == target["table_id"], "reference table")
    need(type(a["available"]) is bool and type(a["exclusive"]) is bool,
         "anchor flags")
    b, seq = a["box"], a["ids"]
    need(b is None or box(b), "bad anchor box")
    need(seq is None or ids(seq, len(points)), "bad reference ids")
    if a["available"]:
        need(box(b) and isinstance(seq, list) and seq != [], "available anchor without geometry")
        need(all(inside(points[i], b) and inside(points[i], target["table_box"])
                 for i in seq or ()), "inconsistent sealed anchor")


def check_row_ref(a, points, target):
    """Row anchors carry core_ids (a subset of ids) and leader_ids (sealed leader words, inside the table)."""
    check_ref(a, points, target)
    need(ids(a["core_ids"], len(points)) and set(a["core_ids"]) <= set(a["ids"] or ()), "bad core ids")
    lead = a["leader_ids"]
    need(ids(lead, len(points)) and lead == sorted(lead) and (lead == [] or len(lead) >= 3)
         and all(inside(points[i], target["table_box"]) for i in lead)
         and not set(lead) & set(a["core_ids"]), "bad leader ids")


def inventory(m):
    """Expand the sealed cases into jobs, independently of any arm output."""
    panel, targets = m["panel"], m["targets"]
    need(m["schema"] == "blind-v090/1" and panel in DESIGN, "manifest schema/panel")
    need(set(m["grid_sha256"]) == {"docling", "tatr"}, "grid seals")
    for h in [m["wheel_sha256"], m["row_policy_sha256"], m["replay_sha256"], *m["grid_sha256"].values()]:
        need(isinstance(h, str) and re.fullmatch("[0-9a-f]{64}", h), "bad seal")
    need(len(targets) <= 300, "target cap")

    for points in m["pages"].values():
        need(all(isinstance(pt, list) and len(pt) == 2
                 and all(type(x) in (int, float) and math.isfinite(x) for x in pt)
                 for pt in points), "bad page centres")
    for t in targets.values():
        points = m["pages"][t["document"]]
        need(all(type(t[x]) is int and t[x] >= 0 for x in ("row_index", "col_index")),
             "target slot")
        need(t["page"] == 1 and box(t["table_box"]), "single-page table geometry")
        cluster = t["clusters"][DESIGN[panel][0]]
        need(isinstance(cluster, str) and cluster, "missing cluster")
        for r in t["refs"].values():
            check_row_ref(r["row"], points, t)
            for a in [r["leaf"], r["value"], *r["ancestors"]]:
                check_ref(a, points, t)
            need(type(r["value"]["symbol_available"]) is bool, "symbol flag")

    jobs, wire, variants = {}, {}, {}
    for c in m["cases"]:
        i, v, group = c["target_id"], c["variant"], c["group"]
        t = targets[i]
        need(v in ("plain", "scoped") and (i, v) not in variants,
             "duplicate/bad variant")
        need(isinstance(group, str) and group and group not in wire,
             "duplicate/bad replay group")
        need(c["document"] == t["document"] and c["value"] == t["value"],
             "case identity")
        need(set(c["controls"]) == set(KINDS), "missing control dispositions")
        need(v != "scoped" or (panel != "P2" and c["scope"]), "invalid scope")
        need(v != "plain" or c["scope"] == [], "plain scope")
        need(isinstance(c["scope"], list)
             and all(isinstance(s, str) and s for s in c["scope"]), "scope parts")
        for f in ("row_collision", "request_collision", "page_vocabulary"):
            need(type(c[f]) is bool, f)
        for f in ("heading_repeats", "heading_spans_columns", "label_repeats",
                  "dot_leaders", "multirow_header"):
            need(type(t["strata"][f]) is bool, f)
        need(t["strata"]["page_rotation"] in (0, 90, 180, 270), "page rotation")

        variants[i, v] = c
        wire[group] = (i, v)
        wr = c.get("wrong_row")
        requests = {"positive": (c["statement"], c["quote"], c["value"], "target")}
        if c.get("wrong_statement") is not None:
            requests["same_row"] = (
                c["wrong_statement"], c["quote"], c["wrong"], "target")
        if wr is not None:
            need(wr["ref"] != "target", "wrong-row control reused target reference")
            requests["wrong_row"] = (wr["statement"], wr["quote"], c["value"], wr["ref"])

        for k in KINDS:
            ctl = c["controls"][k]
            need(ctl["truth"] in TRUTH, "control truth")
            if k in requests:
                d = ctl["donor"]
                need(type(d["row"]) is int and type(d["col"]) is int
                     and d["row"] >= 0 and d["col"] >= 0
                     and isinstance(d["value"], str), "donor")
                if k == "same_row":
                    need(d["value"] == c["wrong"] and d["row"] == t["row_index"]
                         and d["col"] != t["col_index"], "wrong same-row donor")
                else:
                    need(d["col"] == t["col_index"] and d["row"] == wr["physical_row"]
                         and d["row"] != t["row_index"], "wrong alternate-row cell")
            else:
                need(ctl["truth"] != "definitely_false" and ctl["reason"],
                     "unscheduled control")

        for k, (statement, quote, value, rid) in requests.items():
            need(all(isinstance(x, str) and x for x in (statement, quote, value)),
                 "empty request")
            ref = t["refs"][rid]
            if v == "scoped":
                need([a["text"] for a in ref["ancestors"]] == c["scope"],
                     "reference chain")
            key = (i, v, k)
            need(key not in jobs, ("duplicate job", key))
            jobs[key] = (statement, quote, value, ref)

    need({i for i, v in variants if v == "plain"} == set(targets),
         "missing plain positive")
    return variants, wire, jobs


def read_rows(m, sha, logs, wire, jobs):
    need(set(logs) == set(ARMS), "missing or extra arm")
    all_rows = {}
    for arm in ARMS:
        log, rows = logs[arm], {}
        need(log["arm"] == RAW.get(arm, arm), ("wrong replay arm", arm))
        need(log["manifest_sha256"] == sha
             and log["wheel_sha256"] == m["wheel_sha256"]
             and log["row_policy_sha256"] == m["row_policy_sha256"]
             and log.get("replay_sha256") == m["replay_sha256"],
             ("wrong provenance", arm))
        need(log.get("settings") == SETTINGS[RAW.get(arm, arm)], ("wrong replay settings", arm, log.get("settings")))
        for provider in ("tatr", "docling"):
            if arm.startswith(provider):
                need(log.get("grids_sha256") == m["grid_sha256"][provider],
                     ("wrong grids", arm))

        for r in log["rows"]:
            need(r["group"] in wire, ("unknown group", arm, r["group"]))
            i, v = wire[r["group"]]
            k = (i, v, r["kind"])
            need(k in jobs and k not in rows, ("unexpected/duplicate job", arm, k))
            statement, quote, value, _ = jobs[k]
            fields = dict(panel=m["panel"], target_id=i, variant=v, page=1,
                          statement=statement, quote=quote, candidate=value)
            need(all(r[name] == expected for name, expected in fields.items()
                     if name in r), ("job metadata mismatch", arm, k))
            need(r["document"] == m["targets"][i]["document"]
                 and r["positive"] is (r["kind"] == "positive"),
                 ("job identity", arm, k))
            need(type(r["approved"]) is bool and type(r["located"]) is bool
                 and isinstance(r["proofs"], list), ("bad result", arm, k))
            status = r.get("status", "ok")
            need(status in ("ok", "timeout", "error")
                 and (status == "ok" or not r["approved"]),
                 ("bad terminal status", arm, k))
            if r["positive"]:
                need("audit" in r or status != "ok", "missing legacy audit field")
                need(r.get("audit") is None or type(r["audit"]) is bool,
                     "bad legacy audit")
            rows[k] = r

        need(set(rows) == set(jobs),
             ("incomplete arm", arm, sorted(set(jobs) - set(rows))[:5]))
        all_rows[arm] = rows
    return all_rows


def role(selected, ref, points, table, scoped, ignore=frozenset()):
    """ignore: word ids exempt from this role's test (for the row role only: the reference row's sealed
    leader_ids, leader dots printed outside a text-tight label box)."""
    if selected is None or selected == [] or not ref["available"]:
        return "unavailable"
    need(ids(selected, len(points)), "malformed selected ids")
    selected = [i for i in selected if i not in ignore]
    if not selected:
        return "unavailable"
    if any(not inside(points[i], ref["box"]) or not inside(points[i], table)
           for i in selected):
        return "fail"
    if ref["ids"] is not None:
        chosen = set(selected)
        if [i for i in ref["ids"] if i in chosen] != selected:
            return "fail"
    if scoped and (not ref["exclusive"] or ref["ids"] is None):
        return "unavailable"
    return "pass"


def strict(m, t, variant, ref, proofs, leaders=True):
    """leaders=False: the all-word sensitivity audit (no row-role exemption)."""
    if len(proofs) != 1:
        return "unavailable", {}, variant == "scoped"
    proof = proofs[0]
    points = m["pages"][t["document"]]
    scoped = variant == "scoped"
    foreign = (proof.get("document", t["document"]) != t["document"]
               or proof.get("page", 1) != t["page"])

    def check(a, chosen):
        return "fail" if foreign else role(chosen, a, points, t["table_box"], scoped)

    def check_row():
        if foreign:
            return "fail"
        a, selected = ref["row"], proof.get(ROLES["row"])
        if selected is None or selected == []:
            return "unavailable"
        need(ids(selected, len(points)), "malformed selected row ids")
        exempt = frozenset(a["leader_ids"]) if leaders else frozenset()
        if exempt & set(selected) and not set(selected) & set(a["core_ids"]):
            return "unavailable"
        return role(selected, a, points, t["table_box"], scoped, exempt)

    states = {k: check_row() if k == "row" else check(ref[k], proof.get(field)) for k, field in ROLES.items()}
    path_missing = False
    if scoped:
        chain = proof.get("ancestor_word_ids")
        refs = ref["ancestors"]
        if chain is not None:
            need(isinstance(chain, list), "bad path evidence")
        if chain is not None and len(chain) > len(refs):
            states["path_length"] = "fail"
        complete = chain is not None and len(chain) == len(refs)
        for n, a in enumerate(refs):
            states[f"ancestor_{n}"] = check(a, chain[n] if complete else None)
        path_missing = any(states[f"ancestor_{n}"] == "unavailable"
                           for n in range(len(refs)))

    if "fail" in states.values():
        state = "fail"
    elif "unavailable" in states.values():
        state = "unavailable"
    else:
        state = "pass"
    return state, states, path_missing


def strata(c, t):
    v, s = c["variant"], t["strata"]
    simple = v == "plain" and not (s["heading_repeats"] or s["heading_spans_columns"])
    collision = c["row_collision"] or c["request_collision"]
    flags = (
        True, v == "plain", simple, simple and not collision, v == "scoped",
        v == "plain" and not simple, c["page_vocabulary"],
        simple and c["page_vocabulary"], collision, s["label_repeats"],
        s["dot_leaders"], s["multirow_header"], s["page_rotation"] != 0,
    )
    return [k for k, on in zip(STRATA, flags) if on]


def contrast(pairs, seed=None, loo=False):
    """Each tuple is (cluster, B_success, A_success). Report B minus A."""
    gained = sum(b and not a for _, b, a in pairs)
    lost = sum(a and not b for _, b, a in pairs)
    n, net = len(pairs), gained - lost
    buckets = defaultdict(lambda: [0, 0])
    for g, b, a in pairs:
        buckets[g][0] += int(b) - int(a)
        buckets[g][1] += 1
    clusters = [buckets[k] for k in sorted(buckets)]
    c = len(clusters)
    out = dict(n=n, gained=gained, lost=lost, clusters=c,
               pp=100 * net / n if n else None)

    if seed is not None:
        ci = None
        if c >= 2:
            rng = random.Random(seed)
            draws = []
            for _ in range(10000):
                x = size = 0
                for _ in range(c):
                    u, v = rng.choice(clusters)
                    x += u
                    size += v
                draws.append(x / size * 100)
            draws.sort()
            ci = [draws[250], draws[9749]]
        out["ci95_pp"] = ci

    if loo:
        vals = [100 * (net-x) / (n-size) for x, size in clusters if size < n]
        out["leave_one_journal_out_pp"] = [min(vals), max(vals)] if vals else None
    return out


def counts(values, keys):
    c = Counter(values)
    return {k: c[k] for k in keys}


def summarize(vkeys, variants, details):
    keys = sorted(vkeys)
    pos = [details[i, v, "positive"] for i, v in keys]
    single = [d for d in pos if d["proposals"] == 1]
    ok = [d for d in pos if d["approved"]]
    levels = ("pass", "fail", "unavailable")

    controls = {}
    for kind in KINDS:
        buckets = {}
        for truth in TRUTH:
            vk = [(i, v) for i, v in keys
                  if variants[i, v]["controls"][kind]["truth"] == truth]
            rows = [details[i, v, kind] for i, v in vk if (i, v, kind) in details]
            buckets[truth] = dict(
                slots=len(vk), run=len(rows), not_run=len(vk) - len(rows),
                approved=sum(r["approved"] for r in rows),
                status=counts((r["status"] for r in rows), ("ok", "error", "timeout")),
            )
        designated = {}
        for truth in TRUTH:  # diagnostic: the designated-table label of the same controls
            rows = [details[i, v, kind] for i, v in keys if (i, v, kind) in details
                    and variants[i, v]["controls"][kind].get("designated_truth") == truth]
            designated[truth] = dict(run=len(rows), approved=sum(r["approved"] for r in rows))
        controls[kind] = dict(
            false_approvals=buckets["definitely_false"]["approved"],
            denominator=buckets["definitely_false"]["run"], by_truth=buckets,
            by_designated_table_truth=designated,
        )

    failures = Counter(k for d in single for k, v in d["roles"].items() if v == "fail")
    assessed = Counter(k for d in single for k, v in d["roles"].items()
                       if v != "unavailable")
    return dict(
        physical_targets=len({i for i, v in keys}), positives=len(pos),
        located=sum(d["located"] for d in pos), approved=len(ok),
        approved_strict=sum(d["strict"] == "pass" for d in ok),
        approval_audit=counts((d["strict"] for d in ok), levels),
        approved_strict_all_words=sum(d["strict_all_words"] == "pass" for d in ok),
        approval_audit_all_words=counts((d["strict_all_words"] for d in ok), levels),
        legacy_A8_approved=counts((d["A8"] for d in ok), levels),
        path_audit_unavailable_approved=sum(d["path_audit_unavailable"] for d in ok),
        value_symbol_available=sum(d["symbol_available"] for d in pos),
        positive_status=counts((d["status"] for d in pos), ("ok", "error", "timeout")),
        controls=controls,
        latent=dict(
            zero=sum(d["proposals"] == 0 for d in pos), one=len(single),
            several=sum(d["proposals"] > 1 for d in pos),
            assessable=sum(d["strict"] != "unavailable" for d in single),
            fully_assessed=sum("unavailable" not in d["roles"].values() for d in single),
            failed=sum(d["strict"] == "fail" for d in single),
            role_failures=dict(failures), role_assessable=dict(assessed),
            proxy_observed=sum(d["mismatch"] is not None for d in single),
            proxy_mismatch=sum(d["mismatch"] is True for d in single),
        ),
    )


def score(m, sha, logs):
    variants, wire, jobs = inventory(m)
    rows = read_rows(m, sha, logs, wire, jobs)
    panel = m["panel"]
    unit, seed = DESIGN[panel]
    sets = {s: [] for s in STRATA}
    for (i, v), c in variants.items():
        for s in strata(c, m["targets"][i]):
            sets[s].append((i, v))

    report = dict(panel=panel, manifest_sha256=sha, physical_targets=len(m["targets"]),
                  jobs=len(jobs), arms={}, secondary={})
    success, success_all = {}, {}
    for arm, rr in rows.items():
        ds = {}
        for (i, v, k), r in sorted(rr.items()):
            t = m["targets"][i]
            ref = jobs[i, v, k][3]
            proofs = r["proofs"]
            state, roles, missing = strict(m, t, v, ref, proofs)
            state_all = strict(m, t, v, ref, proofs, leaders=False)[0]
            observed = proofs[0].get("observed") if len(proofs) == 1 else None
            a8 = r.get("audit")
            ds[i, v, k] = dict(
                target_id=i, variant=v, kind=k, status=r.get("status", "ok"),
                verdict=r["verdict"], reasons=r["reasons"], approved=r["approved"],
                located=r["located"], proposals=len(proofs), strict=state, roles=roles,
                strict_all_words=state_all,
                path_audit_unavailable=missing,
                symbol_available=ref["value"]["symbol_available"],
                A8="unavailable" if a8 is None else "pass" if a8 else "fail",
                mismatch=(norm(observed) != norm(t["value"])
                          if k == "positive" and observed is not None else None),
            )
        success[arm] = {
            (i, v): ds[i, v, "positive"]["approved"]
                    and ds[i, v, "positive"]["strict"] == "pass"
            for i, v in variants
        }
        success_all[arm] = {
            (i, v): ds[i, v, "positive"]["approved"]
                    and ds[i, v, "positive"]["strict_all_words"] == "pass"
            for i, v in variants
        }
        report["arms"][arm] = dict(
            strata={s: summarize(ks, variants, ds) for s, ks in sets.items()},
            jobs=list(ds.values()),
        )

    def pairs(b, a, s, table=None):
        table = table or success
        return [(m["targets"][i]["clusters"][unit], table[b][i, v], table[a][i, v])
                for i, v in sorted(sets[s])]

    report["primary_local_minus_docling"] = contrast(
        pairs("local", "docling", "simple_plain"), seed, loo=panel == "P3")
    # Sensitivity (frozen): the same contrast under the all-word strict audit (no leader exemption).
    report["sensitivity_all_words_local_minus_docling"] = contrast(
        pairs("local", "docling", "simple_plain", success_all), seed, loo=panel == "P3")
    for b, a in SECONDARY:
        report["secondary"][b + "_minus_" + a] = {
            s: contrast(pairs(b, a, s)) for s in STRATA
        }
    return report


def old_grid(record):
    """Historical FinTabNet cell iterator for the ambiguous-false subcount."""
    html = record["html"]
    tokens = iter(html["structure"]["tokens"])
    raw = iter(html["cells"])
    occupied, entries = set(), []
    row, col = -1, 0
    for tok in tokens:
        if tok == "<tr>":
            row, col = row + 1, 0
        elif tok in ("<td>", "<td"):
            attrs = {}
            if tok == "<td":
                for attr in tokens:
                    if attr == ">":
                        break
                    k, v = attr.strip().split("=")
                    attrs[k] = int(v.strip('"'))
            while (row, col) in occupied:
                col += 1
            w, h = attrs.get("colspan", 1), attrs.get("rowspan", 1)
            occupied.update((r, c) for r in range(row, row+h) for c in range(col, col+w))
            chars = next(raw)["tokens"]
            txt = " ".join("".join(
                t for t in chars if not re.fullmatch(r"</?[a-z]+>", t, re.I)
            ).split())
            entries.append((row, col, w, txt))
            col += w
    return entries


def legacy(panel_dir, run, flavor, run_label=None):
    data = load(panel_dir / "manifest.json")
    cs = {c["group"]: c for c in data["cases"]}
    flags = load(panel_dir / "printed_stratum.json")["flags"]

    def simple(g):
        s = cs[g]["strata"]
        return not (s["heading_repeats"] or s["heading_spans_columns"])

    sets = {
        "all": set(cs),
        "unambiguous": {g for g in cs if simple(g)},
        "unambiguous_printed": {g for g in cs if simple(g) and flags[g]["printed_text"]},
    }
    rows = {a: load(run / (a + ".json"))["rows"] for a in OLD}
    needed = {
        cs[r["group"]]["table_id"] for rr in rows.values() for r in rr
        if not r["positive"] and r["approved"] and r["kind"] == "same_row"
        and not simple(r["group"])
    }
    grids = {}
    if flavor == "ftn" and needed:
        src = panel_dir / "data/fintabnet/FinTabNet_1.0.0_cell_test.jsonl"
        with src.open(encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                if rec["table_id"] in needed:
                    grids[rec["table_id"]] = old_grid(rec)
        need(set(grids) == needed, "missing historical annotation")

    def elsewhere(c):
        value = norm(c["wrong"])
        if flavor == "pmc":
            return any(int(j) != c["col_index"] and norm(x) == value and leaf == c["heading"]
                       for j, (x, leaf) in c["row_leaves"].items())
        entries, r = grids[c["table_id"]], c["row_index"]
        for y, j, width, x in entries:
            if y != r or j == c["col_index"] or norm(x) != value:
                continue
            for z in sorted({yy for yy, _, _, _ in entries if yy < r}, reverse=True):
                leaf = next((txt for yy, k, w, txt in entries
                             if yy == z and k <= j < k+w and txt), None)
                if leaf:
                    if leaf == c["heading"]:
                        return True
                    break
        return False

    res = dict(run=str(run) if run_label is None else run_label, arms={}, paired={})
    approvals = {}
    for a, rr in rows.items():
        approvals[a] = {r["group"]: r["approved"] for r in rr if r["positive"]}
        expected = {(g, k) for g, c in cs.items()
                    for k in ("positive", "same_row", "wrong_row")
                    if k != "wrong_row" or c.get("wrong_row")}
        need(len(rr) == len(expected)
             and {(r["group"], r["kind"]) for r in rr} == expected,
             ("historical job mismatch", a))
        block = {}
        for s, gs in sets.items():
            pos = [r for r in rr if r["positive"] and r["group"] in gs]
            ok = [r for r in pos if r["approved"]]
            one = [r for r in pos if len(r["proofs"]) == 1]
            neg = [r for r in rr if not r["positive"] and r["group"] in gs]
            bad = [r for r in neg if r["approved"]]
            d = dict(
                targets=len(pos), approved=len(ok), located=sum(bool(r["located"]) for r in pos),
                audit_pass=sum(r.get("audit") is True for r in ok),
                audit_fail=sum(r.get("audit") is False for r in ok),
                audit_unavailable=sum(r.get("audit") is None for r in ok),
                false_same_row=sum(r["kind"] == "same_row" for r in bad),
                false_wrong_row=sum(r["kind"] == "wrong_row" for r in bad),
                wrong_row_controls=sum(r["kind"] == "wrong_row" for r in neg),
                latent_coordinate=sum(r.get("audit") is False for r in one),
                latent_reference_free=sum(
                    p.get("observed") is not None and norm(p["observed"]) != norm(cs[r["group"]]["value"])
                    for r in one for p in r["proofs"]),
            )
            if s == "all":
                amb = [r for r in bad if not simple(r["group"])]
                identical = sum(elsewhere(cs[r["group"]])
                                for r in amb if r["kind"] == "same_row")
                d.update(ambiguous_false_under_identical_heading=identical,
                         ambiguous_false_other=len(amb)-identical)
            block[s] = d
        res["arms"][a] = block

    for a, b in OLD_PAIRS:
        block = {}
        for s in ("unambiguous", "unambiguous_printed"):
            d = contrast([(cs[g]["company"], approvals[b][g], approvals[a][g])
                          for g in sorted(sets[s])], 20261128)
            block[s] = dict(gained=d["gained"], lost=d["lost"], pp=round(d["pp"], 2),
                            ci=[round(x, 2) for x in d["ci95_pp"]], companies=d["clusters"])
        res["paired"][a + "->" + b] = block
    return res


def selftest():
    from copy import deepcopy

    h, g, jh = "1"*64, "2"*64, "3"*64

    def anchor(i):
        return dict(text=str(i), box=[10*i, 0, 10*i+2, 2], ids=[i],
                    available=True, table_id="T", exclusive=True)

    ref = dict(row=anchor(0), leaf=anchor(1), value=anchor(2), ancestors=[anchor(3)])
    ref["value"]["symbol_available"] = True
    ref["row"].update(core_ids=[0], leader_ids=[])
    target = dict(
        document="D", row_index=1, col_index=1, page=1, table_id="T",
        table_box=[0, 0, 32, 2], value="20", clusters={"journal": "J"},
        strata=dict(heading_repeats=True, heading_spans_columns=False,
                    label_repeats=False, dot_leaders=False, multirow_header=True,
                    page_rotation=0),
        refs={"target": ref},
    )
    c = dict(
        target_id="x", document="D", value="20", variant="plain", group="p", scope=[],
        statement="plain +", quote="Q", wrong_statement="plain -", wrong="30",
        controls={"same_row": dict(truth=TRUTH[1], donor=dict(row=1, col=2, value="30")),
                  "wrong_row": dict(truth="unresolved", reason="no donor", donor=None)},
        page_vocabulary=True, row_collision=False, request_collision=False,
    )
    sc = dict(c, variant="scoped", group="s", scope=["3"],
              statement="scoped +", wrong_statement="scoped -")
    m = dict(schema="blind-v090/1", panel="P3", cases=[c, sc], targets={"x": target},
             pages={"D": [[1,1], [11,1], [21,1], [31,1], [101,1], [5,1]]},
             wheel_sha256=h, row_policy_sha256=h, replay_sha256=h, grid_sha256={"docling":g, "tatr":jh})
    pf = dict(row_words=[0], heading_words=[1], value_words=[2], observed="20",
              ancestor_word_ids=[[4]])  # another table, same page
    rr = [dict(group=v["group"], kind=k, document="D", positive=k=="positive",
               approved=True, located=True, proofs=[pf], audit=True, verdict="supports", reasons=[])
          for v in m["cases"] for k in ("positive", "same_row")]
    logs = {
        a: dict(arm=RAW.get(a, a), manifest_sha256=h, wheel_sha256=h, row_policy_sha256=h, replay_sha256=h,
                settings=deepcopy(SETTINGS[RAW.get(a, a)]),
                grids_sha256=jh if a.startswith("tatr") else g, rows=deepcopy(rr))
        for a in ARMS
    }

    def rejected(mm, ll):
        try:
            score(mm, h, ll)
        except ValueError:
            return
        raise AssertionError("invalid input accepted")

    rejected(m, {a:l for a,l in logs.items() if a != "nearest"})
    l = deepcopy(logs)
    l["native"]["rows"].append(l["native"]["rows"][0])
    rejected(m, l)
    l["native"]["rows"] = l["native"]["rows"][:-2]
    rejected(m, l)
    rejected(dict(m, cases=m["cases"] + [c]), logs)

    report = score(m, h, logs)
    s = report["arms"]["local"]["strata"]
    assert s["scoped"]["approval_audit"]["fail"] == 1
    assert s["scoped"]["legacy_A8_approved"]["pass"] == 1
    assert s["plain"]["controls"]["same_row"]["denominator"] == 0
    assert s["plain"]["controls"]["same_row"]["by_truth"][TRUTH[1]]["approved"] == 1
    assert report["primary_local_minus_docling"]["ci95_pp"] is None

    good = deepcopy(m)
    good["targets"]["x"]["strata"]["heading_repeats"] = False
    only_plain = dict(good, cases=[c])
    trial = deepcopy(logs)
    for log in trial.values():
        log["rows"] = [r for r in log["rows"] if r["group"] == "p"]
    trial["docling"]["rows"][0]["proofs"] = []
    d = score(only_plain, h, trial)["primary_local_minus_docling"]
    assert (d["n"], d["gained"], d["lost"], d["pp"], d["ci95_pp"]) == (1, 1, 0, 100, None)
    trial["tatr"]["grids_sha256"] = g
    rejected(only_plain, trial)
    bad_settings = deepcopy(logs)
    bad_settings["native"]["settings"]["grid_confirmation"] = True
    rejected(m, bad_settings)

    del pf["ancestor_word_ids"]
    assert strict(m, target, "scoped", ref, [pf])[0] == "unavailable"

    # Row role: a sealed leader word of the reference row (word 5: in the table, outside the label box) is exempt
    # only when the row anchor lists it, never in the all-word audit, never alone, never for the value role.
    lead = dict(pf, row_words=[0, 5])
    assert strict(m, target, "plain", ref, [lead])[1]["row"] == "fail"
    lref = deepcopy(ref)
    lref["row"]["leader_ids"] = [5]
    assert strict(m, target, "plain", lref, [lead])[1]["row"] == "pass"
    assert strict(m, target, "plain", lref, [lead], leaders=False)[1]["row"] == "fail"
    assert strict(m, target, "plain", lref, [dict(pf, row_words=[5])])[1]["row"] == "unavailable"
    assert strict(m, target, "plain", lref, [dict(pf, value_words=[2, 5])])[1]["value"] == "fail"
    bad = deepcopy(m)
    bad["targets"]["x"]["refs"]["target"]["row"]["leader_ids"] = [4]  # outside the table box
    rejected(bad, logs)
    d = contrast([("A", True, False), ("B", False, True)], 20261203, True)
    assert d["ci95_pp"] == [-100, 100]
    assert d["leave_one_journal_out_pp"] == [-100, 100]


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("score")
    p.add_argument("manifest", type=Path)
    p.add_argument("run", type=Path)
    p.add_argument("sealed_sha256")
    p = sub.add_parser("complete", help="exit 0 iff an attempt is complete (no scoring)")
    p.add_argument("manifest", type=Path)
    p.add_argument("run", type=Path)
    p.add_argument("sealed_sha256")
    p = sub.add_parser("compat")
    p.add_argument("flavor", choices=["pmc", "ftn"])
    p.add_argument("panel_dir", type=Path)
    p.add_argument("run", type=Path)
    p.add_argument("--run-label")
    p.add_argument("--check", type=Path)
    sub.add_parser("selftest")
    a = parser.parse_args()

    if a.mode == "selftest":
        selftest()
        print("selftest passed")
        return

    if a.mode == "compat":
        result = legacy(a.panel_dir, a.run, a.flavor, a.run_label)
        if a.check:
            need(result == load(a.check), "historical report differs")
    else:
        blob = a.manifest.read_bytes()
        sha = hashlib.sha256(blob).hexdigest()
        need(sha == a.sealed_sha256, "wrong Seal 2 manifest")
        logs, hashes = {}, {}
        for arm in ARMS:
            raw = RAW.get(arm, arm)
            paths = [p for p in (a.run / (arm + ".json"), a.run / arm / (raw + ".json"))
                     if p.is_file()]
            need(len(paths) == 1, ("missing or duplicate arm file", arm))
            blob_log = paths[0].read_bytes()
            logs[arm] = json.loads(blob_log, object_pairs_hook=obj)
            hashes[arm] = hashlib.sha256(blob_log).hexdigest()
        m = json.loads(blob, object_pairs_hook=obj)
        if a.mode == "complete":
            # Completion without scoring: every arm's log has the right provenance and exactly the job set.
            variants, wire, jobs = inventory(m)
            read_rows(m, sha, logs, wire, jobs)
            print("complete")
            return
        result = score(m, sha, logs)
        result["log_sha256"] = hashes

    print(json.dumps(result, sort_keys=True, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
