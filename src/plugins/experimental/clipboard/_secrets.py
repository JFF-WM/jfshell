"""Finds passwords, tokens and the like in a copied text. Nothing here touches GTK.

Two answers: ``whole`` says that the entry is a secret, ``spans`` where one stands in a
longer text. Being wrong only hides something, so a guess is enough for both. A finding
that is ``sure`` is more: the history forgets it, so there it is rather no than yes.
"""

import re
import string
from dataclasses import dataclass
from typing import List, Optional, Tuple

from src.shared.i18n import tr



PASSWORD, TOKEN = tr("Password"), tr("Access token")
KEY, CARD, PHRASE = tr("Private key"), tr("Card number"), tr("Recovery phrase")
MASK = "•" * 8
# A longer text is not searched: it is a file, and is looked at whenever the list opens.
LONGEST = 100_000


@dataclass(frozen=True)
class Finding:
    name: str
    sure: bool


# Tokens that say what they are

_TOKENS = re.compile(
    r"(?<![\w-])(?:gh[pousr]_\w{20,}|github_pat_\w{20,}|gl(?:pat|rt|dt|ptt)-[\w-]{16,}|"
    r"sk-[\w-]{20,}|[srp]k_(?:live|test)_\w{16,}|whsec_[\w+/=]{16,}|"
    r"xox[abeprs]-[\w-]{10,}|xapp-[\w-]{20,}|(?:AKIA|ASIA)[0-9A-Z]{16}|AIza[\w-]{30,}|"
    r"ya29\.[\w-]{20,}|SG\.[\w-]{16,}\.[\w-]{16,}|npm_\w{30,}|pypi-[\w-]{30,}|"
    r"hf_[A-Za-z]{30,}|dckr_pat_[\w-]{20,}|shp(?:at|ca|pa|ss)_\w{20,}|"
    r"AGE-SECRET-KEY-1[0-9A-Z]{40,}|\d{8,10}:AA[\w-]{32,}|"
    r"eyJ[\w-]+\.eyJ[\w-]+\.[\w-]+)(?![\w-])"
)
_KEY_BLOCK = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----.*?"
    r"(?:-----END (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----|\Z)",
    re.S,
)
_CARD = re.compile(r"(?<![\w.-])\d(?:[ -]?\d){14,15}(?![\w-])")
_CARD_START = re.compile(r"4|5[0-8]|2[2-7]|3[47]|6(?:011|3|4|5)")

# Secrets that stand behind a name

_PASSWORDS = r"passw(?:or)?d|passphrase|passcode|pwd|senha|contrase[nñ]a|passwort|mot de passe"
_OTHERS = r"secret|token|(?:api|access|private|encryption|signing)[_ -]?key|credential"
_NAMED = re.compile(
    rf"(?P<name>{_PASSWORDS}|{_OTHERS})(?P<rest>[\w -]{{0,30}}?)[\"']?\s{{0,3}}"
    r"(?::=|=>|=|:)[ \t]{0,3}(?:\"(?P<double>[^\"\n]{4,300})\"|'(?P<single>[^'\n]{4,300})'|"
    r"(?P<bare>[^\s\"'][^\s]{3,300}))",
    re.I,
)
_IS_PASSWORD = re.compile(_PASSWORDS, re.I)
_BEHIND = [
    re.compile(pattern, re.I)
    for pattern in (
        # https://user:password@host
        r"://[^\s/:@]{0,100}:(?P<value>[^\s/@]{1,200})@",
        r"[?&#](?:password|passwd|pwd|senha)=(?P<value>[^&\s#]{3,300})",
        r"\botpauth://\S{0,300}?[?&]secret=(?P<value>\w{8,200})",
        r"\s--?(?:password|passwd|pass|pw)[ =][\"']?(?P<value>[^\s\"'$<{][^\s\"']{3,200})",
        r"\bauthorization[\"']?\s*[:=]\s*[\"']?(?:bearer|basic|token)\s+(?P<value>[\w~+/.=-]{8,2000})",
        r"\bsshpass\s+-p\s*[\"']?(?P<value>[^\s\"'$]{3,200})",
        r"\bcurl\b[^\n]{0,300}?\s(?:-u|--user)[ =]?[\"']?[^\s:\"']{1,100}:(?P<value>[^\s\"'$]{3,200})",
    )
]
# The same, but only when it looks like no word
_BEHIND_ODD = [
    re.compile(pattern, re.I)
    for pattern in (
        r"\bbearer\s+(?P<value>[\w~+/.=-]{12,2000})",
        r"[?&#](?:\w{0,20}token|\w{0,20}key|sig|signature|\w{0,20}secret|auth|code)="
        r"(?P<value>[\w~+/.=%-]{12,2000})",
        r"\s--?(?:token|api-?key|secret)[ =][\"']?(?P<value>[^\s\"'$<{]{12,2000})",
    )
]
# What stands in the place of a secret
_NO_VALUE = re.compile(
    r"\$[\w({]|\$$|[<{%]|/|~|\.{2,}|(?:os|env|process|self|this|config|settings|args)\.|"
    r"(?:none|null|nil|true|false|undefined|string|str|text|bytes|password|senha|token|secret|"
    r"required|optional|hidden|your[_-].*|example.*)[,;.]?$",
    re.I,
)
_IN_ADDRESS = re.compile(r"[?&][\w-]{0,30}\Z")
_CALL_OR_FIELD = re.compile(r"[A-Za-z_]\w*(?:\(|\[|\.[A-Za-z_])")

# Words on their own

_LINK = re.compile(r"[a-z][\w+.-]*://", re.I)
_MAIL = re.compile(r"\S+@\S+\.[A-Za-z]{2,}$")
_COLOR = re.compile(r"#[0-9a-fA-F]{3,8}$")
_ORDINARY = re.compile(
    # Names after a sign, amounts, emphasis, percent signs of an address
    r"[#@$][\w/-]+$|[A-Za-z]{0,3}\$?[\d.,]+[%$€]?$|([*_~`]+).*\1$|.*%[0-9A-Fa-f]{2}|"
    # Paths, versions, calls, members
    r"[~./]|.*/.*/|.*\d\.\d|.*(?:::|->|=>|&&|\|\|)|\w+\(.*\)|\w+=[^=]*$"
)
# Known by everyone who guesses
_COMMON = re.compile(
    r"(?:password|passw0rd|senha|admin|qwerty|letmein|welcome|iloveyou|abc|root|changeme|"
    r"asdf|zxcvbn|dragon|monkey|football|mudar)[\W_]?(?:123\w{0,5}|\d{2,4})[!@#.*]?$",
    re.I,
)
# Marks that names and numbers don't have
_STRONG = set(string.punctuation) - set("-_./:,+&")
_PHRASE_SIZES = (12, 15, 18, 21, 24)
_SMALL_WORDS = frozenset(
    "the and for with that this from are was you not but have has its into your our "
    "que com para uma por mais dos das ele ela".split()
)


def _kinds(text: str) -> List[int]:
    return [
        1 if c.islower() else 2 if c.isupper() else 3 if c.isdigit() else 4 for c in text
    ]


def _changes(kinds: List[int]) -> int:
    return sum(a != b for a, b in zip(kinds, kinds[1:]))


def _is_random(text: str) -> bool:
    """A password that a program made: sure enough to forget it."""
    if not 10 <= len(text) <= 128 or re.search(r"\s", text):
        return False
    if _LINK.search(text) or _COLOR.match(text) or _MAIL.match(text):
        return False
    if re.fullmatch(r"[0-9a-fA-F-]+", text) or re.search(r"%2[0-9A-F]|%3[A-F]", text):
        return False
    # Paths, file names, versions, code, identifiers
    if re.search(r"[(){}<>\[\];=`\"']|^[~./]|/.*/|\.\w{1,5}$|\d\.\d|::|->", text):
        return False
    kinds = _kinds(text)
    if not {1, 2, 3} <= set(kinds):
        return False
    changes = _changes(kinds) / (len(text) - 1)
    if set(text) & _STRONG | set(text) & {"&"}:
        return changes >= 0.3
    return len(text) >= 14 and changes >= 0.45 and kinds.count(3) >= 3


def _may_be_password(text: str) -> bool:
    """Also what a person made up, or a short one."""
    if not 8 <= len(text) <= 128 or re.search(r"\s", text):
        return False
    if _LINK.search(text) or _MAIL.match(text) or _COLOR.match(text):
        return False
    if _COMMON.match(text):
        return True
    if re.fullmatch(r"[0-9a-fA-F-]+", text):
        return False
    kinds = _kinds(text)
    marks = set(text) & _STRONG
    letters, digits = {1, 2} & set(kinds), kinds.count(3)
    has_word = re.search(r"[A-Za-z][a-z]{3,}", text) is not None
    if len(marks) >= 3 and letters and digits and not has_word:
        # Too odd for a path or a piece of code
        return True
    if _ORDINARY.match(text):
        return False
    if marks:
        if re.search(r"[\"'`;{}<>|\\=]", text) or not letters or not digits:
            return False
        at = re.fullmatch(r"([\w.-]+)@([\w.-]+)", text)
        if at:
            # user@host is not one, Senha@123 and P@ssw0rd are
            return bool(
                re.fullmatch(r"\d{3,}", at.group(2)) or re.search(r"[a-z]\d[a-z]", text)
            )
        return True
    if not text.isalnum() or not text.isascii() or has_word:
        return False
    if len(letters) == 2:
        return digits >= 2 and _changes(kinds) / (len(text) - 1) >= 0.45
    return letters == {1} and len(text) >= 10 and digits >= 3 and _changes(kinds) >= 5


def _is_card(text: str) -> bool:
    digits = [int(c) for c in text if c.isdigit()]
    if not _CARD_START.match("".join(map(str, digits))) or len(set(digits)) < 3:
        return False
    total = 0
    for place, digit in enumerate(reversed(digits)):
        if place % 2:
            digit = digit * 2 - 9 if digit > 4 else digit * 2
        total += digit
    return total % 10 == 0


def _is_phrase(text: str) -> bool:
    """The words that bring a wallet back."""
    words = text.split()
    return (
        len(words) in _PHRASE_SIZES
        and all(re.fullmatch(r"[a-z]{3,8}", word) for word in words)
        and len(set(words)) > len(words) * 0.8
        and not _SMALL_WORDS & set(words)
    )


def whole(text: str) -> Optional[Finding]:
    """What the text is when all of it is a secret."""
    text = text.strip()
    if text.startswith("-----BEGIN ") and _KEY_BLOCK.match(text):
        return Finding(KEY, True)
    if len(text) > 4096:
        return None
    if _TOKENS.fullmatch(text):
        return Finding(TOKEN, True)
    if _is_random(text):
        return Finding(PASSWORD, True)
    if _may_be_password(text):
        return Finding(PASSWORD, False)
    if _CARD.fullmatch(text) and _is_card(text):
        return Finding(CARD, False)
    if _is_phrase(text):
        return Finding(PHRASE, False)
    return None


def _is_odd(value: str) -> bool:
    """Letters and digits mixed as no name has them."""
    return any(c.isdigit() for c in value) and any(c.isalpha() for c in value)


def _named_value(match) -> Optional[Tuple[int, int]]:
    """Where the secret of ``name = value`` is, None when the value is none."""
    group = next(g for g in ("double", "single", "bare") if match.group(g) is not None)
    start, end = match.span(group)
    value = match.group(group)
    if group == "bare":
        if _CALL_OR_FIELD.match(value):
            return None
        kept = value.rstrip(",;)]}\"'")
        if _IN_ADDRESS.search(match.string, 0, match.start()):
            kept = re.split(r"[&#]", kept)[0]
        end -= len(value) - len(kept)
        value = kept
    elif " " in value:
        # A label or a sentence
        return None
    if len(value) < 4 or _NO_VALUE.match(value) or _LINK.match(value):
        return None
    if len(set(value.lower())) < 3 and not value.isdigit():
        return None
    # PASSWORD=word, as in an .env file
    from_env = match.group("name").isupper() and "=" in match.group(0)
    if _IS_PASSWORD.fullmatch(match.group("name")):
        is_word = value.isalpha() or not re.search(r"[\d]|[^\w-]", value)
        return None if group == "bare" and is_word and not from_env else (start, end)
    length = 8 if from_env or group != "bare" else 12
    return (start, end) if len(value) >= length and _is_odd(value) else None


def spans(text: str) -> List[Tuple[int, int]]:
    """Where secrets stand in a text, in order and without overlaps."""
    if len(text) > LONGEST:
        return []
    found = [match.span() for match in _TOKENS.finditer(text)]
    if "PRIVATE KEY" in text:
        found += [match.span() for match in _KEY_BLOCK.finditer(text)]
    found += [match.span() for match in _CARD.finditer(text) if _is_card(match.group())]
    for match in _NAMED.finditer(text):
        place = _named_value(match)
        if place:
            found.append(place)
    for pattern in _BEHIND:
        found += [
            match.span("value")
            for match in pattern.finditer(text)
            if not _NO_VALUE.match(match.group("value"))
        ]
    for pattern in _BEHIND_ODD:
        found += [
            match.span("value")
            for match in pattern.finditer(text)
            if _is_odd(match.group("value"))
        ]
    merged: List[Tuple[int, int]] = []
    for start, end in sorted(found):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def masked(text: str, places: List[Tuple[int, int]]) -> str:
    """The text with dots, always as many, where its secrets are."""
    parts, at = [], 0
    for start, end in places:
        parts += [text[at:start], MASK]
        at = end
    return "".join(parts) + text[at:]


_MANAGERS = re.compile(
    r"keepass|bitwarden|1password|lastpass|dashlane|enpass|proton.?pass|nordpass|"
    r"passwordsafe|\bsecrets\b|seahorse|kwalletmanager|buttercup|roboform|keeper",
    re.I,
)


def from_manager(text: str, app: str) -> bool:
    """One word copied in a password manager. Addresses and mail names are not secret."""
    text = text.strip()
    return bool(
        _MANAGERS.search(app)
        and 0 < len(text) <= 256
        and not re.search(r"\s", text)
        and not _LINK.match(text)
        and not _MAIL.match(text)
    )
