from .model import Profile


def load(payload: dict) -> Profile:
    return Profile(
        display_name=payload["display_name"],
        tags=tuple(payload.get("tags", [])),
        active=payload.get("active", True),
    )


def dump(profile: Profile) -> dict:
    return {
        "version": 2,
        "display_name": profile.display_name,
        "tags": list(profile.tags),
        "active": profile.active,
    }
