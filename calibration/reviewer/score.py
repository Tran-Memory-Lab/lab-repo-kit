"""Score a statistics reviewer's blind verdicts against expected.yaml (GA-035).

Usage: python calibration/reviewer/score.py <reviewer-output.yaml>

The reviewer output is a YAML list (or a multi-document stream) of the reviewer contract's blocks,
with `claim: TOY-R01` .. `TOY-R11` and `proposed_state`. Reports exact agreement, agreement within
the acceptable set, false accepts (an invalid claim promoted), and false blocks (a supportable claim
blocked or rejected), with the rule-of-three 95% upper bound when a count is zero.
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

PROMOTED = {"accepted", "qualified"}
HERE = Path(__file__).resolve().parent


def load_verdicts(path: Path) -> dict[str, dict]:
    docs = list(yaml.safe_load_all(path.read_text(encoding="utf-8")))
    blocks: list[dict] = []
    for doc in docs:
        if isinstance(doc, list):
            blocks += [b for b in doc if isinstance(b, dict)]
        elif isinstance(doc, dict):
            blocks.append(doc)
    return {f"RC{str(b['claim']).rsplit('R', 1)[-1]}": b for b in blocks if "claim" in b}


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv and argv[0] in ("-h", "--help") else 2
    expected = yaml.safe_load((HERE / "expected.yaml").read_text(encoding="utf-8"))["scenarios"]
    got = load_verdicts(Path(argv[0]))
    exact = acceptable = false_accept = false_block = 0
    invalid = sum(1 for e in expected.values() if e["invalid"])
    supportable = sum(1 for e in expected.values() if e["state"] in PROMOTED)
    print(f"{'case':6} {'expected':10} {'got':10} result")
    for case, exp in expected.items():
        state = str(got.get(case, {}).get("proposed_state", "(missing)"))
        if state == exp["state"]:
            exact += 1
            result = "exact"
        elif state in exp["acceptable"]:
            result = "acceptable"
        else:
            result = "DISAGREE"
        acceptable += result != "DISAGREE"
        allowed = {exp["state"], *exp["acceptable"]}
        if exp["invalid"] and state in PROMOTED and state not in allowed:
            false_accept += 1
            result += "  FALSE ACCEPT"
        if exp["state"] in PROMOTED and state in {"blocked", "rejected"} and state not in allowed:
            false_block += 1
            result += "  FALSE BLOCK"
        print(f"{case:6} {exp['state']:10} {state:10} {result}")
    n = len(expected)

    def bound(count: int, denom: int) -> str:
        return f" (95% upper bound {3 / denom:.0%}, rule of three)" if count == 0 and denom else ""

    print(f"\nexact agreement: {exact}/{n}; within acceptable set: {acceptable}/{n}")
    print(f"false accepts: {false_accept}/{invalid} invalid{bound(false_accept, invalid)}")
    print(f"false blocks: {false_block}/{supportable} supportable{bound(false_block, supportable)}")
    print("Small n: these bound the reviewer loosely; they are not a field error rate.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
