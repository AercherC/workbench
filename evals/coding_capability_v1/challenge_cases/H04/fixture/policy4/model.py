from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    subject: str
    action: str
    effect: str
