"""Server-side validation for the personal data people type into the forms.

The HTML ``pattern`` attributes use the same rules, but they are a convenience
only: a request sent straight to a route is checked here as well.

Matriculation number
    UTeM matriculation numbers start with a letter that states the level - ``B``
    for a Bachelor's degree, ``D`` for a Diploma - followed by digits. The two
    documented examples are ``B032410375`` and ``D032410375``. The number of
    digits has changed between intakes, and the project's own CV reader already
    accepts one letter B-D followed by 7 to 10 digits, so the same range is
    accepted here. Nothing else is invented: a value outside it is reported,
    not silently changed.

Phone number
    Malaysian formats are accepted, with or without spaces or dashes:
    ``012-3456789``, ``0123456789``, ``+6012-3456789``, ``60123456789``.
    Every number is stored in one form, ``+60XXXXXXXXX``, so two spellings of
    the same number compare equal.

Name
    Letters of any script, spaces, hyphens, apostrophes and full stops. Real
    names such as "Nur Aisyah binti Ahmad", "Anne-Marie O'Neill" and
    "Muhammad bin Abu Bakar" pass. Digits and markup do not.
"""

import re

# One level letter and 7 to 10 digits. Existing numbers of both lengths pass.
MATRIC_RE = re.compile(r"^([BD])[0-9]{7,10}$")

# A Malaysian subscriber number after the country code or trunk zero.
PHONE_RE = re.compile(r"^(?:1[0-9]{7,9}|[3-9][0-9]{7,8})$")

NAME_SEPARATORS = frozenset(" .'-’")


def normalise_matric(raw):
    """Upper-case, without spaces or hyphens, ready to store."""
    return re.sub(r"[\s-]", "", (raw or "")).upper()


def matric_error(raw):
    """A sentence the student can act on, or None when the value is fine."""
    value = normalise_matric(raw)

    if not value:
        return "Enter your matriculation number."

    if not MATRIC_RE.match(value):
        return ("A UTeM matriculation number is one letter (B for a degree, "
                "D for a diploma) followed by 7 to 10 digits, for example "
                "B032410375. Check the number and try again.")

    return None


def normalise_phone(raw):
    """'+60XXXXXXXXX', or None when the number cannot be read."""
    text = (raw or "").strip()

    if not text:
        return None

    plus = text.startswith("+")
    digits = re.sub(r"[^0-9]", "", text)

    if plus and digits.startswith("60"):
        local = digits[2:]
    elif digits.startswith("60") and len(digits) > 10:
        local = digits[2:]
    elif digits.startswith("0"):
        local = digits[1:]
    else:
        return None

    if not PHONE_RE.match(local):
        return None

    return "+60" + local


def phone_error(raw):
    """A sentence, or None. An empty number is allowed everywhere."""
    text = (raw or "").strip()

    if not text:
        return None

    if normalise_phone(text) is None:
        return ("Enter a Malaysian phone number, for example 012-3456789 or "
                "+6012-3456789.")

    return None


def name_error(raw):
    """A sentence, or None. Rejects digits, markup and control characters."""
    value = (raw or "").strip()

    if len(value) < 2:
        return "Enter your full name."

    if len(value) > 100:
        return "The name is too long (100 characters maximum)."

    if not any(character.isalpha() for character in value):
        return "Enter a name that contains letters."

    for character in value:
        if character.isalpha() or character.isspace():
            continue
        if character in NAME_SEPARATORS:
            continue
        return ("A name may contain letters, spaces, hyphens, apostrophes and "
                "full stops only.")

    return None
