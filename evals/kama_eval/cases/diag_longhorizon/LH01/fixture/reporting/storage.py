"""JSON file storage for record dicts."""

import json


# Save records (list of dicts) to a JSON file
def save_records(path, records):
    with open(path, "w", encoding="utf-8") as f:
        json.dump([dict(r) for r in records], f, ensure_ascii=False, indent=2)


# Load records from a JSON file
def load_records(path):
    with open(path, encoding="utf-8") as f:
        return [dict(r) for r in json.load(f)]
