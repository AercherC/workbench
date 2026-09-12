"""Text renderers for record dicts."""


# Render records as an aligned text table (sorted by id)
def render_table(records):
    rows = sorted(records, key=lambda r: r["id"])
    lines = ["id | title | score | tags"]
    for r in rows:
        lines.append(f"{r['id']} | {r['title']} | {r['score']:.2f} | {','.join(r['tags'])}")
    return "\n".join(lines)


# Render records as a minimal HTML list (sorted by id)
def render_html(records):
    rows = sorted(records, key=lambda r: r["id"])
    items = "".join(f"<li>{r['title']} ({r['score']:.2f})</li>" for r in rows)
    return f"<ul>{items}</ul>"
