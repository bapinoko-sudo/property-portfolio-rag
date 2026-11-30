"""Retrieval eval: does search put a document that holds the answer in the top results?

Scores every search mode (vector, hybrid, rerank) on evals/retrieval_cases.jsonl and prints hit@1,
hit@3 and mean reciprocal rank for each, so a retrieval change is judged by measurement.
A case lists every document that genuinely contains the answer (tenant and landlord guides overlap).
Exits non-zero if the default mode's hit@3 falls below the threshold, so CI fails on a regression.
No LLM or API key is involved. Run: python -m evals.run_retrieval
"""
import json
import sys
from pathlib import Path

from app import store

THRESHOLD = 0.9
K = 5


def score(conn, cases, mode, verbose=False):
    hit1 = hit3 = 0
    reciprocal = 0.0
    for case in cases:
        ranked = [hit["source"] for hit in store.search(conn, case["question"], K, mode)]
        rank = next((i + 1 for i, source in enumerate(ranked) if source in case["sources"]), None)
        hit1 += rank == 1
        hit3 += rank is not None and rank <= 3
        reciprocal += 1 / rank if rank else 0
        if verbose and rank != 1:
            print(f"  rank {rank}: {case['question']} (got {ranked[0]})")
    n = len(cases)
    return hit1 / n, hit3 / n, reciprocal / n


def main() -> int:
    lines = Path(__file__).with_name("retrieval_cases.jsonl").read_text(encoding="utf-8").splitlines()
    cases = [json.loads(line) for line in lines if line.strip()]
    with store.connect() as conn:
        chunks = store.ingest(conn)  # the eval must not depend on whatever state the database was left in
        print(f"{len(cases)} cases over {chunks} chunks\n")
        print(f"{'mode':<8} {'hit@1':>6} {'hit@3':>6} {'mrr':>6}")
        results = {}
        for mode in store.MODES:
            results[mode] = score(conn, cases, mode)
            print(f"{mode:<8} {results[mode][0]:>6.2f} {results[mode][1]:>6.2f} {results[mode][2]:>6.2f}")
        print(f"\nmisses at rank 1 for the default mode ({store.DEFAULT_MODE}):")
        score(conn, cases, store.DEFAULT_MODE, verbose=True)
    return 0 if results[store.DEFAULT_MODE][1] >= THRESHOLD else 1


if __name__ == "__main__":
    sys.exit(main())
