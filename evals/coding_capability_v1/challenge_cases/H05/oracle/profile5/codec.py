from .model import Profile


def _tags(values) -> tuple[str, ...]:
    result = []
    for value in values:
        tag = str(value).strip()
        if tag and tag not in result:
            result.append(tag)
    return tuple(result)


def load(payload: dict) -> Profile:
    version = payload.get("version", 1)
    if version == 1:
        name = payload.get("name")
        active = True
    elif version == 2:
        name = payload.get("display_name")
        active = bool(payload.get("active", True))
    else:
        raise ValueError("unsupported profile version")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("profile name is required")
    return Profile(display_name=name.strip(), tags=_tags(payload.get("tags", [])), active=active)


def dump(profile: Profile) -> dict:
    return {
        "version": 2,
        "display_name": profile.display_name,
        "tags": list(profile.tags),
        "active": profile.active,
    }
