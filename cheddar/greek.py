"""Greek: talk to Cheddar in Greek and it answers in Greek.

Everything inside is in English. A Greek sentence becomes an English command: the usual ones by the list below, at once and without
the internet, all others through Claude. The answers go the other way. Without Claude, what isn't in the lists stays English.
"""

import logging
import re
from difflib import SequenceMatcher

from . import CheddarError, text

log = logging.getLogger("cheddar")

LETTERS = re.compile(r"[\u0370-\u03ff\u1f00-\u1fff]")
# "Έι Τσένταρ", and what speech recognition makes of it.
WAKE = re.compile(r"(?:\w{1,5} ){0,2}?\w{0,2}(?:χ?σ|τσ|τζ|τ|ξ|χ)ε[νδ]?[τδ][αεο]ρ?(?= |$)|(?:h?[eai]{1,3}(?:gh)?(?:[td]e?)? ?)(?:[tdsczj]{1,2}h?|c) ?e?n ?[dt][aei]r(?= |$)")

THINGS = {"κλειδια": "keys", "κλειδι": "key", "πορτοφολι": "wallet", "κινητο": "phone", "τηλεφωνο": "phone", "γυαλια": "glasses", "γυαλια ηλιου": "sunglasses",
          "ακουστικα": "headphones", "φορτιστη": "charger", "φορτιστησ": "charger", "τσαντα": "bag", "σακιδιο": "backpack", "ρολοι": "watch", "τηλεκοντρολ": "remote",
          "χειριστηριο": "remote", "κουπα": "mug", "ποτηρι": "glass", "μπουκαλι": "bottle", "βιβλιο": "book", "λαπτοπ": "laptop", "ταμπλετ": "tablet", "ομπρελα": "umbrella",
          "ψαλιδι": "scissors", "στυλο": "pen", "αναπτηρα": "lighter", "αναπτηρασ": "lighter", "καπελο": "hat", "μπουφαν": "jacket", "παπουτσια": "shoes", "διαβατηριο": "passport",
          "ταυτοτητα": "id card", "φωτογραφικη μηχανη": "camera", "δαχτυλιδι": "ring", "κολιε": "necklace", "ατμιστικο": "vape", "βειπ": "vape"}
COLOURS = {"κοκκινα": "red", "μπλε": "blue", "πρασινα": "green", "κιτρινα": "yellow", "πορτοκαλι": "orange", "μωβ": "purple", "ροζ": "pink", "λευκα": "white", "ασπρα": "white", "ζεστα": "warm white"}
NUMBERS = {"ενα": 1, "μια": 1, "δυο": 2, "τρια": 3, "τεσσερα": 4, "πεντε": 5, "εξι": 6, "εφτα": 7, "επτα": 7, "οχτω": 8, "οκτω": 8, "εννια": 9, "δεκα": 10, "εντεκα": 11, "δωδεκα": 12,
           "δεκαπεντε": 15, "εικοσι": 20, "εικοσιπεντε": 25, "τριαντα": 30, "σαραντα": 40, "σαρανταπεντε": 45, "πενηντα": 50, "εξηντα": 60}
FOOD = {"γαλα": "milk", "αυγα": "eggs", "ψωμι": "bread", "τυρι": "cheese", "βουτυρο": "butter", "νερο": "water", "καφε": "coffee", "ζαχαρη": "sugar", "λαδι": "oil", "ντοματεσ": "tomatoes",
        "πατατεσ": "potatoes", "κρεμμυδια": "onions", "μακαρονια": "pasta", "ρυζι": "rice", "κοτοπουλο": "chicken", "κιμα": "minced meat", "γιαουρτι": "yoghurt", "φετα": "feta", "μπανανεσ": "bananas",
        "μηλα": "apples", "χαρτι": "toilet paper", "χαρτι υγειασ": "toilet paper"}

# What is said, without accents: what it means. These also match when they were heard in other letters: "tioraine".
PHRASES = {
    "ναι": "yes", "ναι παρακαλω": "yes", "βεβαια": "yes", "οχι": "no", "οχι ευχαριστω": "no", "ευχαριστω": "thanks", "ακυρο": "cancel", "σταματα": "stop", "σταματησε": "stop",
    "τι ωρα ειναι": "what time is it", "τι μερα ειναι": "what day is it", "τι καιρο θα κανει αυριο": "what is the weather tomorrow", "τι καιρο κανει": "what is the weather",
    "θα βρεξει": "will it rain", "θα βρεξει σημερα": "will it rain today", "θα βρεξει αυριο": "will it rain tomorrow",
    "σβησε τα φωτα": "turn off the lights", "κλεισε τα φωτα": "turn off the lights", "αναψε τα φωτα": "turn on the lights", "ανοιξε τα φωτα": "turn on the lights",
    "χαμηλωσε τα φωτα": "dim the lights", "δυναμωσε τα φωτα": "make the lights brighter",
    "ανοιξε την τηλεοραση": "turn on the tv", "αναψε την τηλεοραση": "turn on the tv", "κλεισε την τηλεοραση": "turn off the tv", "σβησε την τηλεοραση": "turn off the tv",
    "δυναμωσε": "turn it up", "δυναμωσε το": "turn it up", "πιο δυνατα": "turn it up", "χαμηλωσε": "turn it down", "χαμηλωσε το": "turn it down", "πιο σιγα": "turn it down",
    "παυση": "pause", "κανε παυση": "pause", "σταματα τη μουσικη": "pause", "συνεχισε": "resume", "επομενο": "next song", "επομενο τραγουδι": "next song", "προηγουμενο": "previous song",
    "καληνυχτα": "good night", "καλημερα": "good morning", "φευγω": "i'm leaving", "φευγουμε": "i'm leaving", "γυρισα": "i'm home", "ηρθα": "i'm home",
    "ποιοσ ηταν εδω σημερα": "who was here today", "ποιοσ ηταν εδω": "who was here", "ειναι κανεισ εδω": "is anyone here", "τι αλλαξε": "what changed", "τι αλλαξε απο το πρωι": "what changed since this morning",
    "τι εχω αυριο": "what do i have tomorrow", "τι εχω σημερα": "what do i have today", "τι εχω αυριο στο ημερολογιο": "what do i have tomorrow", "τι εχω στο ημερολογιο": "what do i have today",
    "τι ειναι αυτο": "what is this", "τι βλεπεισ": "what can you see", "τι λεει εδω": "what does this say", "διαβασε το": "read this", "τι λεει η λιστα για ψωνια": "what's on the shopping list",
    "τι χρειαζομαστε": "what do we need", "τι εχει το ψυγειο": "what's in the fridge", "τι να μαγειρεψω": "what can i cook", "τι να μαγειρεψουμε": "what can i cook",
    "κλεισε το τηλεφωνο": "hang up", "τερματισε την κληση": "hang up", "απαντησε": "answer", "απορριψη": "decline", "κλεισε τον υπολογιστη": "turn off the computer",
    "κλειδωσε τον υπολογιστη": "lock the computer", "τι τραγουδι ειναι αυτο": "what song is this", "λειπει κατι": "do i have everything", "ξεχασα κατι": "do i have everything",
    "τι μπορεισ να κανεισ": "what can you do", "τι ξερεισ να κανεισ": "what can you do", "τι μπορω να πω": "what can i say", "βοηθεια": "help", "ποιεσ λειτουργιεσ εχεισ": "what features do you have",
    "ποιεσ λειτουργιεσ ειναι διαθεσιμεσ": "which features are available", "τι δυνατοτητεσ εχεισ": "what features do you have", "δειξε μου ολεσ τισ λειτουργιεσ": "show me all your features",
    "διερμηνευσε μασ": "interpret for us", "διερμηνευε μασ": "interpret for us", "κανε διερμηνεια": "interpret for us", "κανε μασ διερμηνεια": "interpret for us", "μεταφραζε μασ": "interpret for us",
    "σταματα τη διερμηνεια": "stop interpreting", "σταματα να διερμηνευεισ": "stop interpreting", "σταματα τη μεταφραση": "stop interpreting", "σταματα να μεταφραζεισ": "stop interpreting",
    "μεταφρασε την κληση": "translate the call", "μεταφραζε την κληση": "translate the call", "κρατα σημειωσεισ": "take notes", "κρατησε σημειωσεισ": "take notes",
    "κρατα σημειωσεισ απο την κληση": "take notes of this call", "σταματα τισ σημειωσεισ": "stop the notes", "σταματα να κρατασ σημειωσεισ": "stop taking notes",
}
_MY = r"(?:το |τα |τη |την |τον |ο |η |οι |τουσ |τισ )?"
_things, _foods = ("|".join(sorted(d, key=len, reverse=True)) for d in (THINGS, FOOD))
_N = r"(?:\d+|" + "|".join(sorted(NUMBERS, key=len, reverse=True)) + ")"
PATTERNS = [
    (re.compile(rf"που (?:ειναι|εχω αφησει|αφησα|εβαλα) {_MY}(?P<thing>{_things})(?: μου)?|(?:ειδεσ|βρεσ|ψαξε) {_MY}(?P<b>{_things})(?: μου)?"), lambda m: f"where are my {THINGS[m['thing'] or m['b']]}"),
    (re.compile(rf"(?:κανε|βαλε) (?:τα φωτα |τα )?(?P<c>{'|'.join(COLOURS)})(?: τα φωτα)?"), lambda m: f"make the lights {COLOURS[m['c']]}"),
    (re.compile(rf"(?:βαλε|ξεκινα|κανε)(?: ενα)? (?:χρονομετρο|αντιστροφη μετρηση|ταιμερ)(?: για)? (?P<n>{_N}) (?P<u>λεπτα|λεπτο|ωρεσ|ωρα|δευτερολεπτα)"),
     lambda m: f"set a timer for {_count(m['n'])} {'hours' if m['u'].startswith('ωρ') else 'seconds' if m['u'].startswith('δ') else 'minutes'}"),
    (re.compile(rf"(?:ξυπνα|ξυπνησε) με (?:αυριο )?στισ (?P<n>{_N})(?: (?P<h>και μιση))?(?: το πρωι)?"), lambda m: f"wake me up at {_count(m['n'])}{':30' if m['h'] else ''} am"),
    (re.compile(rf"(?:βαλε|προσθεσε|γραψε) (?P<what>(?:{_foods})(?:(?: και| ) ?(?:{_foods}))*) (?:στη|στην|στισ) (?:λιστα|αγορεσ)(?: για (?:τα )?ψωνια| με τα ψωνια)?"),
     lambda m: f"add {' and '.join(FOOD[f] for f in re.findall(_foods, m['what']))} to the shopping list"),
    (re.compile(r"(?:ανοιξε|αναψε|βαλε) (?:το |την |τον )?(?P<app>youtube|spotify|netflix|discord|steam|google|chrome|unity|facebook|instagram|whatsapp|gmail)"), lambda m: f"open {m['app']}"),
    (re.compile(r"(?:κλεισε) (?:το |την |τον )?(?P<app>youtube|spotify|netflix|discord|steam|chrome|unity|whatsapp)"), lambda m: f"close {m['app']}"),
    (re.compile(r"(?:καλεσε|παρε(?: τηλεφωνο)?|χτυπα|κανε να χτυπησει)(?: στο| το)? (?P<w>κινητο|τηλεφωνο) μου"), lambda m: "call my phone"),
    (re.compile(r"(?:βρεσ|που ειναι) το (?:κινητο|τηλεφωνο) μου"), lambda m: "find my phone"),
    (re.compile(rf"(?:παρε|καλεσε) με (?:τηλεφωνο )?στισ (?P<n>{_N})"), lambda m: f"call me at {_count(m['n'])}"),
    (re.compile(r"(?P<v>βιντεοκλησ\w+ (?:με |σε |στον |στην |στο )?(?:τον |την |το )?|καλεσε με βιντεο (?:τον |την |το )?)(?P<a>\w+)|(?:καλεσε|παρε(?: τηλεφωνο)?|τηλεφωνησε(?: σε| στον| στην)?) (?:τον |την |το )?(?P<b>\w+)"),
     lambda m: f"{'video call' if m['v'] else 'call'} {latin(m['a'] or m['b'])}"),
]

ANSWERS = {
    "Okay.": "Εντάξει.", "On it.": "Έγινε.", "Done.": "Έγινε.", "Yes?": "Ναι;", "Hello.": "Γεια σου.", "Good night.": "Καληνύχτα.", "See you later.": "Τα λέμε μετά.", "I don't know.": "Δεν ξέρω.",
    "Nothing that I noticed.": "Τίποτα που να πρόσεξα.", "I didn't catch that.": "Δεν το έπιασα.", "Paused.": "Σε παύση.", "Playing.": "Παίζει.", "Skipped.": "Επόμενο.", "Call ended.": "Η κλήση τελείωσε.",
    "Declined.": "Απορρίφθηκε.", "Nobody is calling.": "Δεν καλεί κανείς.", "Noted.": "Το σημείωσα.", "I'll remember that.": "Θα το θυμάμαι.", "Forgotten.": "Το ξέχασα.", "Crossed off.": "Το έσβησα.",
    "The shopping list is empty.": "Η λίστα για ψώνια είναι άδεια.", "Nothing today.": "Τίποτα σήμερα.", "Nothing tomorrow.": "Τίποτα αύριο.", "Okay, I won't.": "Εντάξει, δεν θα το κάνω.",
    "I'm interpreting. Wait for me after each sentence.": "Διερμηνεύω. Περιμένετέ με μετά από κάθε πρόταση.", "I stopped interpreting.": "Σταμάτησα να διερμηνεύω.", "I stopped translating.": "Σταμάτησα να μεταφράζω.",
    "I'm taking notes. Say stop taking notes when you're done.": "Κρατάω σημειώσεις. Πείτε σταμάτα τις σημειώσεις όταν τελειώσετε.", "The notes are on my Tools page.": "Οι σημειώσεις είναι στη σελίδα Tools.",
    "Does everybody here agree that I write down what is said?": "Συμφωνείτε όλοι να γράφω ό,τι λέγεται;", "Okay, no notes.": "Εντάξει, χωρίς σημειώσεις.", "Nobody is taking notes.": "Κανείς δεν κρατάει σημειώσεις.",
    "The notes are deleted.": "Οι σημειώσεις διαγράφηκαν.", "Okay, they are deleted.": "Εντάξει, διαγράφηκαν.",
}
ANSWER_PATTERNS = [
    (re.compile(r"I can do (\d+) things, and (\d+|all) of them are ready\. The list is on the screen\."),
     lambda m: f"Μπορώ να κάνω {m[1]} πράγματα, και {'όλα' if m[2] == 'all' else m[2]} είναι έτοιμα. Η λίστα είναι στην οθόνη."),
    (re.compile(r"(?P<n>\S.*) is (?P<v>video )?calling\. Say answer to answer, or decline to decline\."), lambda m: f"Σε καλεί{' με βίντεο' if m['v'] else ''}: {m['n']}. Πες απάντησε, ή απόρριψη."),
    (re.compile(r"(?P<n>\S.*) would like to take notes of this call\. Say yes or no\."), lambda m: f"Θέλει να κρατήσει σημειώσεις από την κλήση: {m['n']}. Πες ναι ή όχι."),
    (re.compile(r"The notes are stopped\. Say yes if (?P<n>.+) may keep them so far, or no\."), lambda m: f"Οι σημειώσεις σταμάτησαν. Να τις κρατήσει ως εδώ; ({m['n']}) Πες ναι ή όχι."),
    (re.compile(r"(?P<n>\S.*) switched on translation\."), lambda m: f"Άνοιξε τη μετάφραση: {m['n']}."),
    (re.compile(r"(?P<n>\S.*) is taking notes now\."), lambda m: f"Κρατάει τώρα σημειώσεις: {m['n']}."),
    (re.compile(r"(?P<n>\S.*) stopped (?:taking|the) notes\."), lambda m: f"Σταμάτησε τις σημειώσεις: {m['n']}."),
    (re.compile(r"(?P<n>\S.*) said yes, so I'm taking notes\."), lambda m: f"Είπε ναι: {m['n']}. Κρατάω σημειώσεις."),
    (re.compile(r"I'm asking (?P<n>.+)\."), lambda m: f"Ρωτάω: {m['n']}."),
    (re.compile(r"Calling (?P<n>.+)\."), lambda m: f"Καλώ: {m['n']}."),
    (re.compile(r"(?P<n>.+) says: (?P<w>.*[\u0370-\u03ff].*)"), lambda m: f"Μήνυμα από: {m['n']}. {m['w']}"),
]

_LATIN = dict(zip("αβγδεζηθικλμνξοπρστυφχψωабвгдежзиклмнопрстуфхцчшыэюя", ["a", "v", "g", "d", "e", "z", "i", "th", "i", "k", "l", "m", "n", "ks", "o", "p", "r", "s", "t", "i", "f", "h", "ps", "o",
              "a", "b", "v", "g", "d", "e", "z", "z", "i", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f", "h", "ts", "ts", "s", "i", "e", "u", "a"]))


def is_greek(words):
    return bool(LETTERS.search(words or ""))


def latin(words):
    """How a Greek word sounds, in our letters: "φειμ" -> "feim"."""
    words = re.sub("ου", "u", re.sub("ει|οι", "i", re.sub("αι", "e", text.bare(words))))
    words = words.replace("μπ", "b").replace("ντ", "d").replace("γκ", "g").replace("τζ", "tz")
    return "".join(_LATIN.get(c, c) for c in words)


def _sound(words):
    """Only the sound, for comparing: "Teoraini" and "τι ώρα είναι" both give "tiorini"."""
    words = re.sub(r"[^a-z]", "", latin(words)).replace("ch", "h").replace("w", "v").replace("y", "i").replace("z", "s").replace("c", "k").replace("x", "ks").replace("ai", "e").replace("e", "i")
    return re.sub(r"(.)\1+", r"\1", words)


def _expected(names):
    """{sound: meaning} of what somebody is likely to say, to recognise it when it was heard badly."""
    out = dict(PHRASES)
    for greek, thing in THINGS.items():
        out[f"που ειναι τα {greek} μου"] = f"where are my {thing}"
    for app in ("youtube", "spotify", "netflix", "discord", "steam"):
        out[f"ανοιξε το {app}"], out[f"κλεισε το {app}"] = f"open {app}", f"close {app}"
    for greek, colour in COLOURS.items():
        out[f"κανε τα φωτα {greek}"] = f"make the lights {colour}"
    for word, n in NUMBERS.items():
        out[f"βαλε χρονομετρο για {word} λεπτα"] = f"set a timer for {n} minutes"
        if n < 12:
            out[f"ξυπνα με στισ {word}"] = f"wake me up at {n} am"
    for name in names:
        out[f"καλεσε τον {name}"], out[f"βιντεοκληση με τον {name}"] = f"call {name}", f"video call {name}"
    return {_sound(k): v for k, v in out.items() if len(k) > 7}


def _likely(words, names):
    sound = _sound(words)
    if not 6 < len(sound) < 50:
        return None
    scores = sorted(((SequenceMatcher(None, s, sound).ratio(), meaning) for s, meaning in _expected(names).items() if abs(len(s) - len(sound)) < 5), reverse=True)
    if not scores or scores[0][0] < 0.78:
        return None
    other = next((score for score, meaning in scores if meaning != scores[0][1]), 0)
    return scores[0][1] if scores[0][0] - other > 0.03 or scores[0][0] > 0.95 else None


def _count(word):
    return int(word) if word.isdigit() else NUMBERS[word]


def after_wake(sentence):
    """What follows "Έι Τσένταρ", or None if the sentence doesn't begin with that."""
    found, words = WAKE.match(text.bare(sentence)), re.findall(r"\S*\w\S*", sentence)
    if found:
        return " ".join(words[len(found[0].split()):])
    for n in (1, 2):    # it was heard badly, but a command follows
        rest = " ".join(words[n:])
        if SequenceMatcher(None, _sound(" ".join(words[:n])).replace("d", "t"), "itsintar").ratio() >= 0.5 and command(rest):
            return rest
    return None


def command(words, names=()):
    """The English for a Greek sentence that I know by heart, or None. `names`: the friends that can be called."""
    t = re.sub(r"\bβαλ(?:ει|α)?\b", "βαλε", text.bare(words))
    t = re.sub(r"^(?:(?:παρακαλω|μπορεισ να|θελω να|σε παρακαλω) )+|(?: (?:παρακαλω|τωρα|σε παρακαλω))+$", "", t)
    if is_greek(t):
        if t in PHRASES:
            return PHRASES[t]
        for pattern, meaning in PATTERNS:
            found = pattern.fullmatch(t)
            if found:
                return meaning(found)
    return _likely(words, names)


def to_english(words, brain, names=(), friends=()):
    """What a Greek sentence means, in English. None if I can't tell. Raises a CheddarError if Claude can't be asked."""
    known = command(words, friends)
    if known or not is_greek(words):
        return known
    if brain is None:
        return None
    return brain.translate(words, "English", names).rstrip(".")


def to_greek(words, brain, names=()):
    """An answer in Greek, or as it is if there is nobody to translate it."""
    if not words or words in ANSWERS or not re.search(r"[a-zA-Z]{2}", words):
        return ANSWERS.get(words, words)
    for pattern, meaning in ANSWER_PATTERNS:
        found = pattern.fullmatch(words)
        if found:
            return meaning(found)
    if brain is None:
        return words
    try:
        return brain.translate(words, "Greek", names)
    except CheddarError:
        return words
