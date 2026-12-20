#!/usr/bin/env python3
"""Write pcb/purchasing.csv (per-board quantities for 1U and 2U) from design.json.

Mouser part numbers follow Mouser's manufacturer prefixes and must be checked
on mouser.com before ordering. Prices are only filled in where a quote was
actually seen (source and date recorded); everything else says "check".
"""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREFIX = {"Texas Instruments": "595-", "Diodes Incorporated": "621-", "NXP": "771-", "Littelfuse": "576-",
          "Bourns": "652-", "Panasonic": "667-", "YAGEO": "603-", "Molex": "538-", "Phoenix Contact": "651-",
          "Wurth Elektronik": "710-"}
# Quotes seen 2026-12-08 (aggregator / vendor pages). Mouser product pages did not load from here.
QUOTES = {
    "4091": ("Pololu direct", "44.95", "pololu.com/product/4091, qty 1; not stocked at Mouser as far as seen"),
    "INA219AIDR": ("Mouser", "1.89", "aggregator figure; LCSC C138706 about 0.73"),
    "LM74700QDBVRQ1": ("Mouser", "check", "aggregator ladders disagree; LCSC C2941042 about 0.56"),
}


def main():
    design = json.loads((ROOT / "design.json").read_text(encoding="utf-8"))
    rows = {}
    for p in design["parts"]:
        if p["group"] == "mechanical":
            continue
        key = (p["manufacturer"], p["mpn"], p["value"], p["footprint"])
        row = rows.setdefault(key, dict(refs=[], u2=0, u1=0))
        row["refs"].append(p["ref"])
        row["u2"] += 1
        row["u1"] += p.get("variant") != "2U"
    out = ROOT / "purchasing.csv"
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["refs", "qty_1U", "qty_2U", "value", "manufacturer", "mpn", "supplier",
                    "supplier_pn", "unit_usd", "note"])
        for (mfr, mpn, value, footprint), row in sorted(rows.items(), key=lambda kv: kv[1]["refs"][0]):
            supplier, price, note = QUOTES.get(mpn, ("Mouser", "check", ""))
            spn = "Pololu #4091" if mpn == "4091" else PREFIX.get(mfr, "") + mpn
            w.writerow([" ".join(row["refs"]), row["u1"], row["u2"], value, mfr, mpn, supplier, spn, price,
                        note or footprint])
        w.writerow(["RV*", "<=50", "<=50", "rivet 0.6 ID / 0.8 OD", "shop stock", "", "shop", "", "",
                    "0.9 mm drill / 1.4 mm land; count from reports/shop-checks.json"])
    print(f"Wrote {out.name}: {len(rows)} lines")


if __name__ == "__main__":
    main()
