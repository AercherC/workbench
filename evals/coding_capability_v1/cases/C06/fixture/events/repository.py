"""内存事件仓库。"""

from events.model import Event
from events.serializer import from_dict, to_dict


def round_trip(event: Event) -> Event:
    return from_dict(to_dict(event))
