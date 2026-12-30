"""Has a password leaked? The page makes the fingerprint of it, and only the first five letters of that go to "Have I Been Pwned".

The password never leaves the browser, and Cheddar never sees it. One that is said out loud is not written down either.
"""

import re
import urllib.request

from . import CheddarError, internet

SITE = "https://api.pwnedpasswords.com/range/"
BIGGEST = 4 << 20
_WORD = r"(?:pass ?word|passcode|passphrase|κωδικ[οό]ς?)"
_BAD = r"(?:leaked|hacked|pwned|breached|compromised|stolen|exposed|safe|secure)"
# What gives the password away: it stands between the word "password" and what is asked about it, or after "check my password".
SAID = (rf"(?:has|have|is|was|check|test)(?: if| whether)?(?: my| the| this)? {_WORD}(?: is)? (?!been |for |of |on )(?P<a>.+?) (?:(?:has |been |was |ever )*){_BAD}(?: .*)?",
        rf"(?:check|test) (?:my |the |this )?{_WORD}(?: is)? (?P<b>(?!for |leak|safety|manager|strength).+)",
        rf"my {_WORD} is (?!not |wrong|incorrect|too )(?P<c>.+)")
_SAID = [re.compile(p, re.I) for p in SAID]
# What may stand there without being a password: "has my password ever been leaked".
_NOTHING = re.compile(rf"(?:(?:ever|been|was|has|is|got|already|online|anywhere|{_BAD})\b ?)*", re.I)


def hidden(words):
    """The same, or without the password if there is one in it: what is heard gets written in the conversation."""
    bare = words.strip(" .?!")
    for pattern in _SAID:
        found = pattern.search(bare)
        if found:
            secret = next(v for v in found.groupdict().values() if v)
            if not _NOTHING.fullmatch(secret):
                return "(something about a password, which I didn't write down)"
    return words


def range_of(prefix, fetch=None):
    """The lines "rest of the fingerprint:how often" for all leaked passwords whose fingerprint begins like this."""
    if not re.fullmatch(r"[0-9A-F]{5}", prefix):
        raise CheddarError("That isn't the start of a fingerprint.")
    request = urllib.request.Request(SITE + prefix, headers={"User-Agent": "Cheddar", "Add-Padding": "true"})     # padding: the size says nothing either
    try:
        with (fetch or internet.opened)(request, 15) as answer:
            return answer.read(BIGGEST).decode("ascii", "replace")
    except (OSError, ValueError):
        raise CheddarError("I couldn't reach the list of leaked passwords. Try again later.") from None
