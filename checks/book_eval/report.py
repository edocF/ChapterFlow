"""Paired item scores and equal-stratum estimates."""

import math
import random
from collections import defaultdict
from statistics import mean

from langfuse import Evaluation

from .judge import METRICS


def item_scores(*, output, **_):
    values = {
        k: int(output[k]) for k in ("pair_delta", "needs_review", "order_agree") if k in output
    }
    for arm in "AB":
        stats = output[arm]
        for name in ("delivered", "elapsed_seconds", "calls", "input_tokens", "output_tokens"):
            values[arm.lower() + "_" + name] = (
                int(stats[name]) if name == "delivered" else stats.get(name, 0)
            )
        for metric, value in output.get("scores", {}).get(arm, {}).items():
            values[arm.lower() + "_" + metric] = value
    values["b_requested_search"] = int(bool(output["B"]["tool_requests"].get("deep_search")))
    return [Evaluation(name=k, value=v) for k, v in values.items()]


def summary(rows, draws=10000):
    if not rows:
        return {}
    groups = defaultdict(list)
    out = {"pairs": len(rows), "needs_review": sum(r.get("needs_review", False) for r in rows)}
    for arm in "AB":
        out[arm + "_delivery"] = mean(int(r[arm]["delivered"]) for r in rows)
        out[arm + "_p95_seconds"] = sorted(r[arm]["elapsed_seconds"] for r in rows)[
            math.ceil(0.95 * len(rows)) - 1
        ]
    out["b_search_request_rate"] = mean(
        int(bool(r["B"]["tool_requests"].get("deep_search"))) for r in rows
    )
    for row in rows:
        group = groups[row["stratum"]]
        if "pair_delta" in row:
            group.append(row)
    for label, d in (("wins", 1), ("ties", 0), ("losses", -1)):
        out[label] = sum(r.get("pair_delta") == d for r in rows)
    for name, group in groups.items():
        if group:
            out["net_" + name] = mean(r["pair_delta"] for r in group)
    out["judged"] = sum(map(len, groups.values()))
    out["both_zero"] = sum(
        not r["scores"]["A"]["facts"] and not r["scores"]["B"]["facts"]
        for group in groups.values()
        for r in group
    )
    # All attempts, including asymmetric delivery and unresolved reviews.
    for label, bound in (("lower", -1), ("upper", 1)):
        out["all_" + label] = mean(
            mean(
                r.get(
                    "pair_delta",
                    bound
                    if r.get("needs_review")
                    else int(r["B"]["delivered"]) - int(r["A"]["delivered"]),
                )
                for r in rows
                if r["stratum"] == name
            )
            for name in groups
        )
    if not all(groups.values()):
        return out
    for arm in "AB":
        for metric in METRICS:
            out[arm + "_" + metric] = mean(
                mean(r["scores"][arm][metric] for r in group) for group in groups.values()
            )
    rng = random.Random(20261214)
    samples = {k: [] for k in ("net", *METRICS)}
    blocks = []
    for group in groups.values():
        blocks.append(
            [
                (r["pair_delta"], *(r["scores"]["B"][m] - r["scores"]["A"][m] for m in METRICS))
                for r in group
            ]
        )
    for i in range(draws + 1):
        totals = dict.fromkeys(samples, 0.0)
        for block in blocks:
            sample = rng.choices(block, k=len(block)) if i else block
            for key, col in zip(samples, zip(*sample, strict=True), strict=True):
                totals[key] += sum(col) / len(block) / len(blocks)
        for key, value in totals.items():
            if i:
                samples[key].append(value)
            else:
                out[key] = value
    for key, values in samples.items():
        values.sort()
        out[key + "_lo"] = values[int(draws * 0.025)]
        out[key + "_hi"] = values[int(draws * 0.975)]
    return out


def run_scores(*, item_results, **_):
    rows = [r.output for r in item_results if isinstance(r.output, dict) and "stratum" in r.output]
    if len(rows) != len(item_results):
        return [Evaluation(name="task_errors", value=len(item_results) - len(rows))]
    return [Evaluation(name="run_" + k, value=v) for k, v in summary(rows).items()]
