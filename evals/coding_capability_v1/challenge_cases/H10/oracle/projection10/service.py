from .model import Event


def project(events: list[Event]) -> dict[str, int]:
    balances = {}
    revisions = {}
    seen = set()
    for event in events:
        if event.event_id in seen:
            continue
        if event.revision != revisions.get(event.account, 0) + 1:
            raise ValueError("non-contiguous revision")
        if event.amount < 0 or event.kind not in {"deposit", "withdraw"}:
            raise ValueError("invalid event")
        next_balance = balances.get(event.account, 0) + (
            event.amount if event.kind == "deposit" else -event.amount
        )
        if next_balance < 0:
            raise ValueError("overdraft")
        seen.add(event.event_id)
        revisions[event.account] = event.revision
        balances[event.account] = next_balance
    return balances
