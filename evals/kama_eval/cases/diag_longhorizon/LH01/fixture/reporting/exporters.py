"""CSV export for record dicts."""

import csv


# Export records to CSV (header id,title,score,tags; tags pipe-joined; sorted by id)
def export_csv(path, records):
    rows = sorted(records, key=lambda r: r["id"])
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["id", "title", "score", "tags"])
        for r in rows:
            writer.writerow([r["id"], r["title"], f"{r['score']:.2f}", "|".join(r["tags"])])
