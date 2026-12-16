"""Preset details the desk can fill into forms on a paired computer.

The phone saves these once; a voice command such as “fill my email” or
“fill my details” types them into whatever field the operator has focused.
Nothing here touches an operating system by itself.
"""
from __future__ import annotations

FIELDS: tuple[tuple[str, str], ...] = (
    ("full_name", "Full name"),
    ("first_name", "First name"),
    ("last_name", "Last name"),
    ("email", "Email"),
    ("phone", "Phone"),
    ("company", "Company"),
    ("address", "Address"),
    ("city", "City"),
    ("state", "State"),
    ("zip", "ZIP / postal code"),
    ("country", "Country"),
    ("username", "Username"),
    ("website", "Website"),
)
LABELS: dict[str, str] = dict(FIELDS)

# The order “fill my details” types values into a form.
ORDER: tuple[str, ...] = (
    "full_name",
    "email",
    "phone",
    "company",
    "address",
    "city",
    "state",
    "zip",
    "country",
    "username",
    "website",
)

ALIASES: dict[str, str] = {
    "name": "full_name",
    "full name": "full_name",
    "my name": "full_name",
    "first": "first_name",
    "first name": "first_name",
    "given name": "first_name",
    "last": "last_name",
    "last name": "last_name",
    "surname": "last_name",
    "email": "email",
    "email address": "email",
    "e-mail": "email",
    "phone": "phone",
    "phone number": "phone",
    "mobile": "phone",
    "cell": "phone",
    "company": "company",
    "business": "company",
    "organization": "company",
    "organisation": "company",
    "address": "address",
    "street": "address",
    "street address": "address",
    "address line 1": "address",
    "city": "city",
    "town": "city",
    "state": "state",
    "province": "state",
    "zip": "zip",
    "zip code": "zip",
    "postal code": "zip",
    "postcode": "zip",
    "country": "country",
    "username": "username",
    "user name": "username",
    "website": "website",
    "web site": "website",
    "url": "website",
}

EVERYTHING = frozenset({"details", "information", "info", "profile", "form", "everything"})
MAX_LENGTH = 200


def clean(raw: dict) -> dict[str, str]:
    """Keep only known, short, non-empty fields."""
    if not isinstance(raw, dict):
        raise ValueError("Preset info must be a set of named fields")
    cleaned: dict[str, str] = {}
    for key, value in raw.items():
        if key not in LABELS:
            raise ValueError(f"Unknown preset field: {key}")
        if not isinstance(value, str):
            raise ValueError(f"{LABELS[key]} must be text")
        value = value.strip()
        if len(value) > MAX_LENGTH:
            raise ValueError(f"{LABELS[key]} must be {MAX_LENGTH} characters or fewer")
        if value:
            cleaned[key] = value
    return cleaned


def field_key(phrase: str) -> str | None:
    """Map what the operator said to a saved field name."""
    return ALIASES.get(" ".join(phrase.casefold().split()))


def entries(profile: dict[str, str], field: str | None = None) -> list[tuple[str, str]]:
    """The label/value pairs a fill command should type, in form order."""
    if field:
        value = profile.get(field)
        return [(LABELS[field], value)] if value else []
    return [(LABELS[key], profile[key]) for key in ORDER if profile.get(key)]
