from .model import Event


def project(events: list[Event]) -> dict[str, int]:
    balances = {}
    for event in events:
        balances[event.account] = balances.get(event.account, 0) + event.amount
    return balances
