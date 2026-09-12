"""Aggregations over record dicts."""


# Average score across records; 0.0 when empty
def average_score(records):
    if not records:
        return 0.0
    return round(sum(r["score"] for r in records) / len(records), 2)


# Group records by tag; tag -> list of records (insertion order)
def by_tag(records):
    grouped = {}
    for r in records:
        for tag in r["tags"]:
            grouped.setdefault(tag, []).append(r)
    return grouped


# Top-N records by score descending, ties broken by id ascending
def top_n(records, n):
    return sorted(records, key=lambda r: (-r["score"], r["id"]))[:n]
