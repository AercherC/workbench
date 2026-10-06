"""Unrelated profile data models kept to make repository navigation realistic."""

from dataclasses import dataclass


@dataclass
class Profile:
    name: str
    role: str = "member"
