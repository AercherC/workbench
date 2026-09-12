"""Record construction and validation (dict-based)."""

REQUIRED_KEYS = ("id", "title", "score", "tags")


# Build one record dict from raw fields
def make_record(id, title, score, tags=None):
    return {
        "id": int(id),
        "title": str(title),
        "score": round(float(score), 2),
        "tags": list(tags) if tags else [],
    }


# Validate a record dict; raise ValueError naming the offending problem
def validate_record(record):
    for key in REQUIRED_KEYS:
        if key not in record:
            raise ValueError(f"missing key: {key}")
    if not isinstance(record["id"], int):
        raise ValueError("id must be int")
    if not isinstance(record["score"], (int, float)):
        raise ValueError("score must be numeric")
    if not isinstance(record["tags"], list):
        raise ValueError("tags must be a list")
    return record


# Merge a patch into a record dict; patch values win, score re-rounded
def merge_record(record, patch):
    merged = dict(record)
    merged.update(patch)
    merged["score"] = round(float(merged["score"]), 2)
    return merged
