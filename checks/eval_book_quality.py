"""Run with python -m checks.eval_book_quality. Without --live the check stays offline."""

import argparse
import asyncio
import hashlib
import json
import os
import random
import re
import shutil
import tempfile
import uuid
from collections import defaultdict
from pathlib import Path

from openai import AsyncOpenAI

from chapterflow.config import load_config
from chapterflow.tracing import flush_langfuse, get_langfuse_client, init_langfuse
from checks.book_eval.author import generate, save
from checks.book_eval.judge import PROMPT, Verdict, bundle, content, delta, judge, reconcile, render
from checks.book_eval.report import item_scores, run_scores, summary

PILOT = Path(__file__).with_name("book_eval") / "pilot.json"


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def schedule(cases, seed):
    rng = random.Random(seed)
    groups = defaultdict(list)
    for case in cases:
        if not re.fullmatch("[a-z0-9_-]+", case["id"]) or case["stratum"] not in (
            "version",
            "synthesis",
            "stable",
        ):
            raise ValueError("invalid case id or stratum")
        if (
            set(case["input"]) != {"title", "goal"}
            or len(case["reference"]["points"]) != 5
            or not case["reference"]["sources"]
        ):
            raise ValueError("invalid public input or reference")
        groups[case["stratum"]].append(case["id"])
    orders = {}
    for ids in groups.values():
        rng.shuffle(ids)
        for i, key in enumerate(ids):
            orders[key] = ["AB" if i % 2 == 0 else "BA", rng.choice(["AB", "BA"])]
    if not orders or len(orders) != len(cases):
        raise ValueError("empty dataset or duplicate case")
    return orders


def normalize(verdict, order):
    return verdict if order == "AB" else Verdict(X=verdict.Y, Y=verdict.X)


def review_packet(folder, case, paths, order):
    """The reviewer sees X/Y only. Keep the manifest and run traces private."""
    packet = folder / "blind"
    packet.mkdir()
    save(packet / "brief.json", {"input": case["input"], "reference": case["reference"]})
    save(packet / "schema.json", Verdict.model_json_schema())
    (packet / "rubric.txt").write_text(PROMPT, encoding="utf8")
    for label, arm in zip("XY", order, strict=True):
        for name in ("text.json", "ch1.png", "ch2.png", "ch3.png"):
            shutil.copyfile(paths[arm] / name, packet / (label + "-" + name))


async def pair(case, orders, root, args, assets):
    key = case["id"]
    folder = root / key
    paths = {a: folder / a for a in "AB"}
    row = {"case": key, "stratum": case["stratum"]}
    if "domain" in case:
        row["domain"] = case["domain"]
    for arm in orders[0]:
        path = paths[arm]
        row[arm] = (
            read(path / "result.json")
            if args.replay
            else await generate(path, arm, case["input"], args.limit, args.timeout)
        )
    if (
        set(row["B"]["tools"]) != set(row["A"]["tools"]) | {"deep_search"}
        or "deep_search" in row["A"]["tools"]
    ):
        raise ValueError("arm contamination")
    if not all(row[a]["delivered"] for a in "AB"):
        return row
    source = Path(args.replay) / key if args.replay else folder
    for arm in "AB":
        path = paths[arm] / "book.json"
        if hashlib.sha256(path.read_bytes()).hexdigest() != row[arm]["sha256"]:
            raise ValueError("changed book")
    if getattr(args, "generate_only", False):
        return {**row, "needs_review": True, "review_status": "awaiting_judge"}
    if args.final:
        original = read(source / "pair.json")
        if not original.get("needs_review"):
            return original
        decision = read(source / "review.json")
        if not decision["reason"].strip():
            raise ValueError("missing review reason")
        review = normalize(Verdict.model_validate(decision["verdict"]), orders[1])
        scores = {"A": review.X.scores(), "B": review.Y.scores()}
        return {
            **original,
            "needs_review": False,
            "scores": scores,
            "pair_delta": delta(scores["A"], scores["B"]),
            "reviewed": True,
        }
    try:
        for arm in "AB":
            path = paths[arm]
            texts = await render(assets, read(path / "book.json"), path)
            save(path / "text.json", texts)
        review_packet(folder, case, paths, orders[1])
        results = []
        async with AsyncOpenAI(
            api_key=os.environ["EVAL_JUDGE_KEY"],
            base_url=os.environ["EVAL_JUDGE_URL"],
            max_retries=0,
            timeout=180,
        ) as client:
            for index, order in enumerate((orders[1], orders[1][::-1])):
                verdict = await judge(client, args.judge, content(case, paths, order))
                save(folder / f"judge-{index}.json", verdict.model_dump())
                results.append(verdict)
        row.update(reconcile(*results) if orders[1] == "AB" else reconcile(*reversed(results)))
    except Exception as exc:
        row.update(needs_review=True, review_error=type(exc).__name__)
        (folder / "judge-error.txt").write_text(str(exc)[:400], encoding="utf8")
    return row


def check_renderer(assets):
    fixture = Path(__file__).resolve().parents[1] / "contracts/fixtures/chapters/valid-minimal.json"
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(render(assets, [read(fixture)], Path(folder)))


def run(args):
    cfg = load_config()
    cases = read(args.dataset)
    orders = schedule(cases, args.seed)
    if args.item:
        cases = [c for c in cases if c["id"] in args.item]
        if not cases or len(cases) != len(set(args.item)):
            raise ValueError("unknown item")
    if args.final and not args.replay:
        raise ValueError("--final requires --replay")
    if args.generate_only and args.replay:
        raise ValueError("--generate-only cannot be combined with --replay")
    if args.split == "main" and args.dataset.resolve() == PILOT.resolve():
        raise ValueError("provide a separate main dataset")
    if min(args.limit, args.timeout) < 1:
        raise ValueError("invalid generation budget")
    if args.check_renderer:
        check_renderer(bundle())
        print("Reader smoke test passed")
    if not args.live:
        print(json.dumps({c["id"]: orders[c["id"]][0] for c in cases}))
        print("Offline only. No generations, uploads or judge requests.")
        return
    if not (args.final or args.generate_only) and not (
        args.judge and all(os.getenv(k) for k in ("EVAL_JUDGE_KEY", "EVAL_JUDGE_URL"))
    ):
        raise ValueError(
            "set EVAL_JUDGE_MODEL, EVAL_JUDGE_KEY and EVAL_JUDGE_URL for a vision judge"
        )
    if not args.replay and (not cfg.get_api_key() or not cfg.tools.web.search.text_provider):
        raise ValueError("configure author and web search")
    assets = None if args.final or args.generate_only else bundle()
    if assets:
        check_renderer(assets)
    name = "livingbook/deep-search-quality-v1/" + args.split
    batch = "ds-" + uuid.uuid4().hex[:12] + ("-final" if args.final else "")
    root = cfg.storage_root / "eval" / batch
    root.mkdir(parents=True)
    print(root, flush=True)
    if args.replay:
        prior = Path(args.replay)
        manifest = read(prior / "manifest.json")
        if manifest["cases"] != cases or manifest["orders"] != {
            c["id"]: orders[c["id"]] for c in cases
        }:
            raise ValueError("replay dataset or order changed")
        for case in cases:
            for arm in "AB":
                new = root / case["id"] / arm
                new.mkdir(parents=True)
                for filename in ("result.json", "book.json"):
                    src = prior / case["id"] / arm / filename
                    if src.exists():
                        (new / filename).write_bytes(src.read_bytes())
    metadata = {
        "judge": "pending" if args.generate_only else args.judge or "manual",
        "author": cfg.agents.defaults.model,
        "seed": str(args.seed),
        "timeout": str(args.timeout),
        "limit": str(args.limit),
        "prompt": hashlib.sha256(PROMPT.encode()).hexdigest(),
        "parent": Path(args.replay).name if args.replay else "",
    }
    if args.replay:
        for key in ("author", "limit", "timeout"):
            metadata[key] = manifest["metadata"][key]
    metadata["manifest"] = save(
        root / "manifest.json",
        {"cases": cases, "orders": {c["id"]: orders[c["id"]] for c in cases}, "metadata": metadata},
    )
    init_langfuse(cfg.langfuse)
    lf = get_langfuse_client()
    if not lf or not lf.auth_check():
        raise RuntimeError("Langfuse unavailable")
    lf.create_dataset(name=name)
    mapping = {}
    for case in cases:
        key = str(uuid.uuid5(uuid.NAMESPACE_URL, name + json.dumps(case, sort_keys=True)))
        mapping[key] = case
        lf.create_dataset_item(
            dataset_name=name,
            id=key,
            input=case["input"],
            expected_output=case["reference"],
            metadata={
                "case": case["id"],
                "stratum": case["stratum"],
                **({"domain": case["domain"]} if "domain" in case else {}),
            },
        )
    items = [item for item in lf.get_dataset(name).items if item.id in mapping]
    if len(items) != len(mapping):
        raise RuntimeError("dataset sync incomplete")

    async def task(*, item):
        case = mapping[item.id]
        row = await pair(case, orders[case["id"]], root, args, assets)
        save(root / case["id"] / "pair.json", row)
        return row

    try:
        result = lf.run_experiment(
            name=name,
            run_name=batch,
            data=items,
            task=task,
            evaluators=[item_scores],
            run_evaluators=[run_scores],
            metadata=metadata,
            max_concurrency=1,
        )
        rows = [read(root / c["id"] / "pair.json") for c in cases]
        if len(result.item_results) != len(rows):
            raise RuntimeError("incomplete experiment")
        report = summary(rows)
        save(root / "report.json", report)
        print(report)
    finally:
        flush_langfuse()


if __name__ == "__main__":
    from dotenv import dotenv_values

    local_env = dotenv_values(Path(__file__).resolve().parents[1] / ".env")
    for key in ("EVAL_JUDGE_URL", "EVAL_JUDGE_KEY", "EVAL_JUDGE_MODEL"):
        if local_env.get(key):
            os.environ.setdefault(key, local_env[key])

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=PILOT)
    parser.add_argument("--split", choices=["pilot", "main"], default="pilot")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--check-renderer", action="store_true")
    parser.add_argument("--generate-only", action="store_true", help="Save both books for later judging")
    parser.add_argument("--item", action="append")
    parser.add_argument("--seed", type=int, default=20261214)
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--limit", type=int, default=120)
    parser.add_argument("--judge", default=os.getenv("EVAL_JUDGE_MODEL"))
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--final", action="store_true")
    run(parser.parse_args())
