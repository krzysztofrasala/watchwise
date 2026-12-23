#!/usr/bin/env python
"""Compare recommendation ranking quality between two (or more) code checkouts.

Usage (build two clean copies, then compare):

    git -C REPO archive 2d8ae56 | tar -x -C /tmp/old    # old code (before neighbor/exclusion fix)
    git -C REPO archive HEAD    | tar -x -C /tmp/new
    python scripts/eval_ranking.py --code /tmp/old --code /tmp/new \
        [--cases scripts/eval/ranking_cases.json] [--top-n 12] [--json out.json]

(data/ is tracked in git, so archives contain the dataset.) Use the project's venv interpreter.

Each --code dir is evaluated in a SUBPROCESS (cwd=DIR, sys.path[0]=DIR, DJANGO_SETTINGS_MODULE=config.settings,
django.setup()) with DATABASE_URL / TMDB_API_KEY / GEMINI_API_KEY / GOOGLE_API_KEY set to "" (no network, no secrets,
WW_PREWARM=0). The worker prints JSON metrics on stdout; the parent prints a side-by-side table (A, B, delta) and
per-case regressions. Only the first two --code dirs are compared in the table; extras appear in the --json output.

Cases file schema (version 1): user_cases (ratings/watchlist/watched/relevant/must_exclude), similar_cases
(movie_id/relevant), group_cases (user1/user2 + relevant/must_exclude).

Metrics (per type = user/similar/group, plus "all" average over cases where defined; null = not applicable):
  hit_rate@N, recall@N, mrr, ndcg@N   - need a non-empty "relevant" list (binary relevance)
  leakage                              - total count of must_exclude ids returned (must be 0)
  returned_ratio                       - len(results) / requested N (1.0 = full list)
  self_in_results                      - similar cases: fraction of cases whose own movie is in the results
  genre_diversity                      - unique genres in the top N results
  mean_vote_count                      - mean vote_count of results (popularity-bias signal)
  group_genre_coverage                 - group cases: share of the two users' top genres present in results
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys

DEFAULT_CASES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "eval", "ranking_cases.json")
SECRET_ENV = ("DATABASE_URL", "TMDB_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY")


# ----------------------------------------------------------------------------- worker (runs inside the checkout)
def _result_id(item):
    for key in ("movie_id", "id"):
        if isinstance(item, dict) and item.get(key) is not None:
            try:
                return int(item[key])
            except (TypeError, ValueError):
                pass
    return None


def _mean(vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


def _rank_metrics(ids, relevant, n):
    top = ids[:n]
    rel = set(int(r) for r in relevant or [])
    if not rel:
        return {"hit_rate": None, "recall": None, "mrr": None, "ndcg": None}
    hits = [1 if i in rel else 0 for i in top]
    mrr = next((1.0 / (p + 1) for p, h in enumerate(hits) if h), 0.0)
    dcg = sum(h / math.log2(p + 2) for p, h in enumerate(hits))
    idcg = sum(1.0 / math.log2(p + 2) for p in range(min(len(rel), n)))
    return {
        "hit_rate": 1.0 if any(hits) else 0.0,
        "recall": sum(hits) / len(rel),
        "mrr": mrr,
        "ndcg": dcg / idcg if idcg else 0.0,
    }


def _worker(code_dir, cases_path, top_n):
    sys.path.insert(0, code_dir)
    os.chdir(code_dir)
    os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
    import django

    django.setup()
    from movies import recommender, services

    df, _ = services.load_dataset()
    catalog = {}
    idcol = "movie_id" if "movie_id" in df.columns else "id"
    for row in df[[c for c in (idcol, "genres_list", "vote_count") if c in df.columns]].to_dict(orient="records"):
        catalog[int(row[idcol])] = row

    def genres_of(item, mid):
        g = item.get("genres_list") if isinstance(item, dict) else None
        if not isinstance(g, (list, tuple)):
            g = (catalog.get(mid) or {}).get("genres_list")
        return [str(x) for x in g] if isinstance(g, (list, tuple)) else None

    def votes_of(item, mid):
        v = item.get("vote_count") if isinstance(item, dict) else None
        if v is None:
            v = (catalog.get(mid) or {}).get("vote_count")
        try:
            return float(v) if v is not None and v == v else None
        except (TypeError, ValueError):
            return None

    def top_genres(ratings, k=3):
        counts = {}
        for mid, stars in (ratings or {}).items():
            if stars >= 4:
                for g in genres_of({}, int(mid)) or []:
                    counts[g] = counts.get(g, 0) + 1
        return [g for g, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:k]]

    def evaluate(case, results, kind):
        items = list(results or [])
        ids = [_result_id(i) for i in items]
        pairs = [(i, m) for i, m in zip(items, ids) if m is not None]
        ids = [m for _, m in pairs]
        top = pairs[:top_n]
        m = _rank_metrics(ids, case.get("relevant"), top_n)
        m["leakage"] = len(set(ids) & set(int(x) for x in case.get("must_exclude") or []))
        m["returned_count"] = len(ids)
        m["returned_ratio"] = len(ids) / top_n
        gl = [genres_of(i, mid) for i, mid in top]
        known = [set(g) for g in gl if g is not None]
        m["genre_diversity"] = len(set().union(*known)) if known else None
        m["mean_vote_count"] = _mean([votes_of(i, mid) for i, mid in top])
        m["self_in_results"] = (1.0 if int(case["movie_id"]) in ids else 0.0) if kind == "similar" else None
        m["group_genre_coverage"] = None
        if kind == "group":
            covs = []
            for u in ("user1", "user2"):
                tg = top_genres({int(k): v for k, v in (case[u].get("ratings") or {}).items()})
                if tg and known:
                    present = set().union(*known)
                    covs.append(sum(1 for g in tg if g in present) / len(tg))
            m["group_genre_coverage"] = _mean(covs)
        return m

    with open(cases_path, encoding="utf-8") as fh:
        spec = json.load(fh)

    def rt(d):
        return {int(k): int(v) for k, v in (d or {}).items()}

    out = {"user": {}, "similar": {}, "group": {}}
    for c in spec.get("user_cases", []):
        try:
            res = recommender.recommend_for_user(
                rt(c.get("ratings")), list(c.get("watchlist") or []), top_n=top_n, lang="PL",
                watched_ids=list(c.get("watched") or []) or None)
            out["user"][c["id"]] = evaluate(c, res, "user")
        except Exception as exc:  # report, don't crash
            out["user"][c["id"]] = {"error": "%s: %s" % (type(exc).__name__, exc)}
    for c in spec.get("similar_cases", []):
        try:
            res = recommender.recommend_movie(int(c["movie_id"]), top_n=top_n)
            out["similar"][c["id"]] = evaluate(c, res, "similar")
        except Exception as exc:
            out["similar"][c["id"]] = {"error": "%s: %s" % (type(exc).__name__, exc)}
    for c in spec.get("group_cases", []):
        try:
            u1, u2 = c["user1"], c["user2"]
            res = recommender.recommend_for_group(
                rt(u1.get("ratings")), list(u1.get("watchlist") or []),
                rt(u2.get("ratings")), list(u2.get("watchlist") or []),
                top_n=top_n, lang="PL",
                user1_watched=list(u1.get("watched") or []) or None,
                user2_watched=list(u2.get("watched") or []) or None)
            out["group"][c["id"]] = evaluate(c, res, "group")
        except Exception as exc:
            out["group"][c["id"]] = {"error": "%s: %s" % (type(exc).__name__, exc)}
    sys.stdout.write("\n@@EVAL_JSON@@" + json.dumps(out) + "\n")


# ----------------------------------------------------------------------------- parent
METRICS = ["hit_rate", "recall", "mrr", "ndcg", "leakage", "returned_ratio", "self_in_results",
           "genre_diversity", "mean_vote_count", "group_genre_coverage"]


def run_checkout(code_dir, cases, top_n):
    env = dict(os.environ)
    for k in SECRET_ENV:
        env[k] = ""
    env.update({"DJANGO_SETTINGS_MODULE": "config.settings", "WW_PREWARM": "0", "PYTHONDONTWRITEBYTECODE": "1"})
    env.pop("PYTHONPATH", None)
    cmd = [sys.executable, os.path.abspath(__file__), "--worker", "--code", code_dir, "--cases", cases,
           "--top-n", str(top_n)]
    proc = subprocess.run(cmd, cwd=code_dir, env=env, capture_output=True, text=True)
    marker = "@@EVAL_JSON@@"
    if proc.returncode != 0 or marker not in proc.stdout:
        tail = (proc.stderr or proc.stdout)[-1500:]
        raise SystemExit("evaluation failed for %s (exit %s):\n%s" % (code_dir, proc.returncode, tail))
    return json.loads(proc.stdout.split(marker, 1)[1].strip().splitlines()[0])


def aggregate(per_type):
    agg = {}
    allcases = []
    for kind, cases in per_type.items():
        ok = [m for m in cases.values() if "error" not in m]
        allcases += ok
        row = {}
        for k in METRICS:
            vals = [m.get(k) for m in ok]
            row[k] = (sum(v for v in vals if v is not None) if k == "leakage" and any(v is not None for v in vals)
                      else _mean(vals))
        row["n_cases"] = len(cases)
        row["errors"] = sum(1 for m in cases.values() if "error" in m)
        agg[kind] = row
    row = {k: (sum(m.get(k) or 0 for m in allcases) if k == "leakage" and allcases else
               _mean([m.get(k) for m in allcases])) for k in METRICS}
    row["n_cases"] = len(allcases)
    agg["all"] = row
    return agg


def fmt(v):
    if v is None:
        return "-"
    return ("%d" % v) if float(v).is_integer() and abs(v) >= 10 else "%.3f" % v


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--code", action="append", required=True, help="checkout dir (repeat for A and B)")
    ap.add_argument("--cases", default=DEFAULT_CASES)
    ap.add_argument("--top-n", type=int, default=12)
    ap.add_argument("--json", dest="json_out")
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.worker:
        return _worker(os.path.abspath(a.code[0]), a.cases, a.top_n)

    dirs = [os.path.abspath(d) for d in a.code]
    cases = os.path.abspath(a.cases)
    if not os.path.exists(cases):
        raise SystemExit("cases file not found: %s" % cases)
    raw = {d: run_checkout(d, cases, a.top_n) for d in dirs}
    aggs = {d: aggregate(raw[d]) for d in dirs}

    A, B = dirs[0], dirs[1] if len(dirs) > 1 else None
    print("A = %s" % A)
    if B:
        print("B = %s" % B)
    print("top_n=%d cases=%s\n" % (a.top_n, cases))
    for kind in ("user", "similar", "group", "all"):
        if kind not in aggs[A] or not aggs[A][kind].get("n_cases"):
            continue
        print("[%s] cases=%s" % (kind, aggs[A][kind]["n_cases"]))
        print("  %-22s %10s %10s %10s" % ("metric", "A", "B", "delta"))
        for k in METRICS:
            va = aggs[A][kind].get(k)
            vb = aggs[B][kind].get(k) if B else None
            if va is None and vb is None:
                continue
            d = (vb - va) if (va is not None and vb is not None) else None
            print("  %-22s %10s %10s %10s" % (k + ("@%d" % a.top_n if k in ("hit_rate", "recall", "ndcg") else ""),
                                              fmt(va), fmt(vb), ("%+.3f" % d) if d is not None else "-"))
        if aggs[A][kind].get("errors") or (B and aggs[B][kind].get("errors")):
            print("  errors: A=%s B=%s" % (aggs[A][kind].get("errors"), aggs[B][kind].get("errors") if B else "-"))
        print()

    if B:
        print("Per-case regressions (B worse than A):")
        found = False
        for kind in ("user", "similar", "group"):
            for cid, ma in raw[A][kind].items():
                mb = raw[B][kind].get(cid, {})
                msgs = []
                if "error" in mb and "error" not in ma:
                    msgs.append("B error: %s" % mb["error"])
                elif "error" not in ma:
                    for k in ("hit_rate", "recall", "mrr", "ndcg", "group_genre_coverage", "returned_ratio"):
                        if ma.get(k) is not None and mb.get(k) is not None and mb[k] < ma[k] - 1e-9:
                            msgs.append("%s %s->%s" % (k, fmt(ma[k]), fmt(mb[k])))
                    if (mb.get("leakage") or 0) > (ma.get("leakage") or 0):
                        msgs.append("leakage %s->%s" % (ma.get("leakage"), mb.get("leakage")))
                    if ma.get("self_in_results") == 0.0 and mb.get("self_in_results") == 1.0:
                        msgs.append("self now in results")
                if msgs:
                    found = True
                    print("  %s/%s: %s" % (kind, cid, "; ".join(msgs)))
        if not found:
            print("  none")
        leaks = {d: aggs[d]["all"].get("leakage") for d in dirs}
        print("\nLeakage (must be 0): " + ", ".join("%s=%s" % (os.path.basename(d.rstrip('/')), fmt(v))
                                                   for d, v in leaks.items()))

    if a.json_out:
        with open(a.json_out, "w", encoding="utf-8") as fh:
            json.dump({"top_n": a.top_n, "runs": {d: {"aggregate": aggs[d], "cases": raw[d]} for d in dirs}}, fh,
                      indent=2)


if __name__ == "__main__":
    main()
