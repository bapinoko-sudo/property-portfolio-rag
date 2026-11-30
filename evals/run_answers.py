"""Answer eval: does the agent's final answer contain the facts it should?

Calls the Claude API, so it needs Anthropic credentials and costs a little per run.
Each case lists substrings that must all appear in the answer (case-insensitive).
Run: python -m evals.run_answers
"""
import sys

from app import store
from app.agent import answer

CASES = [
    ("Which safety certificates are overdue or due in the next 60 days?", ["Placeholder Court", "Sample Street", "Mock Lane"]),
    ("Which property owes the most rent, and how much?", ["Test House", "1,300"]),
    ("Can the tenant at 14 Sample Street keep a dog?", ["yes", "carpet"]),
    ("How often must a gas safety check be done?", ["12 months"]),
    ("What is the tenant's favourite colour at 3 Demo Close?", ["not"]),  # must admit it does not know
]


def main() -> int:
    passed = 0
    with store.connect() as conn:
        store.ingest(conn)  # the eval must not depend on whatever state the database was left in
        for question, expected in CASES:
            text = answer(conn, question)["answer"]
            # Compare with thousands separators removed, so "£1,300" and "£1300" both count.
            normalised = text.lower().replace(",", "")
            missing = [e for e in expected if e.lower().replace(",", "") not in normalised]
            passed += not missing
            print(("PASS" if not missing else f"FAIL missing {missing}"), "-", question)
            if missing:
                print("  answer was:", text)
    print(f"{passed}/{len(CASES)} passed")
    return 0 if passed == len(CASES) else 1


if __name__ == "__main__":
    sys.exit(main())
