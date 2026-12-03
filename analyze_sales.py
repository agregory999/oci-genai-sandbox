"""Runs inside OCI, using only Python's standard library."""
import csv
import json
from collections import defaultdict
from pathlib import Path


def analyze(path):
    totals = defaultdict(lambda: {"previous": 0.0, "current": 0.0})
    products = defaultdict(lambda: {"previous": 0.0, "current": 0.0})
    count = 0
    with open(path, newline="") as stream:
        for row in csv.DictReader(stream):
            revenue = float(row["revenue"])
            totals[row["region"]][row["period"]] += revenue
            products[row["product"]][row["period"]] += revenue
            count += 1

    def summarize(groups):
        return sorted([
            {"name": name, **values,
             "change": round(values["current"] - values["previous"], 2),
             "growth_pct": round(100 * (values["current"] / values["previous"] - 1), 2)
             if values["previous"] else None}
            for name, values in groups.items()
        ], key=lambda row: row["change"], reverse=True)

    return {"rows": count, "regions": summarize(totals), "products": summarize(products)}


if __name__ == "__main__":
    result = analyze("/workspace/sales.csv")
    Path("/workspace/report.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
