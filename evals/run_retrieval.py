"""Retrieval eval: does vector search put the right document in the top results?

Reports hit@1, hit@3 and mean reciprocal rank over evals/retrieval_cases.jsonl.
Exits non-zero if hit@3 falls below the threshold, so CI fails on a retrieval regression.
No LLM or API key is involved. Run: python -m evals.run_retrieval
"""
import json
import sys
from pathlib import Path

from app import store

THRESHOLD = 0.9
K = 5


def main() -> int:
    cases = [json.loads(line) for line in Path(__file__).with_name("retrieval_cases.jsonl").read_text().splitlines()]
    hit1 = hit3 = 0
    reciprocal = 0.0
    with store.connect() as conn:
        store.ingest(conn)  # the eval must not depend on whatever state the database was left in
        for case in cases:
            ranked = [hit["source"] for hit in store.search(conn, case["question"], K)]
            rank = ranked.index(case["source"]) + 1 if case["source"] in ranked else None
            hit1 += rank == 1
            hit3 += rank is not None and rank <= 3
            reciprocal += 1 / rank if rank else 0
            if rank != 1:
                print(f"  rank {rank}: {case['question']} (expected {case['source']}, got {ranked[0]})")
    n = len(cases)
    print(f"cases={n} hit@1={hit1 / n:.2f} hit@3={hit3 / n:.2f} mrr={reciprocal / n:.2f}")
    return 0 if hit3 / n >= THRESHOLD else 1


if __name__ == "__main__":
    sys.exit(main())
