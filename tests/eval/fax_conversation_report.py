"""Describe repeated conversation trials without treating style diagnostics as accuracy."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path


def summarize(report):
    result = {"mode": report["mode"], "turns": len(report["trials"]), "arms": {}}
    for arm in ("baseline", "guided"):
        rows = [row for row in report["trials"] if row.get(arm)]
        phrases = Counter()
        for row in rows:
            tokens = re.findall(r"[a-z']+", row[arm].casefold())
            phrases.update(set(" ".join(tokens[i : i + 5]) for i in range(max(0, len(tokens) - 4))))
        exact = Counter(row[arm].strip().casefold() for row in rows)
        result["arms"][arm] = {
            "responses": len(rows),
            "longest_characters": max((len(row[arm]) for row in rows), default=0),
            "over_210": [
                {"repeat": row["repeat"], "turn": row["turn"]}
                for row in rows
                if len(row[arm]) > 210
            ],
            "exact_repeats": {text: count for text, count in exact.items() if count > 1},
            "repeated_five_word_phrases": dict(
                (phrase, count) for phrase, count in phrases.most_common(12) if count > 1
            ),
            "introducing_openers": sum(
                row[arm].casefold().startswith("introducing") for row in rows
            ),
        }
    changed = Counter(key for row in report["trials"] for key in row["observed"])
    result["observed_facet_counts"] = dict(changed.most_common())
    result["interpretation"] = (
        "Diagnostics require manual review; they are not personality quality or fact accuracy scores."
    )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("reports", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = {
        path.name: summarize(json.loads(path.read_text(encoding="utf-8"))) for path in args.reports
    }
    args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))
