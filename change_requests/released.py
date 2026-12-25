"""HG-160: what this version can answer a request with by itself. The words live beside the code they describe, are reviewed with it, and
only the version that is running can say them, so «اتنفّذ» is never said by a version that does not have the feature.

One entry for each feature, added in the change that builds it:

    "<name>": {
        "ar": "…اتعمل إيه، ويتفتح منين…", "en": "...",     # what it does and where to find it; for every client, so no names
        "tests": ["<app>.<tests>"],                         # the test labels that prove it
        "switch": "",                                       # what the owner must turn on first, one of desk.SWITCHES
        "screen": "/<path>/",                               # optional: where it is. While that module is closed at a client, nothing is said there
        "permissions": ["<app>.<code>"],                    # optional: what whoever asked must hold to use it, or nothing is said to them
    }

An entry here publishes nothing: an answer also needs both signatures, a policy and the running version (``desk_auto``).

No Django here: ``scripts/change_desk.py`` prints the same words for the approver.
"""

import hashlib

FEATURES = {
    "expense-lines": {
        "ar": "تقدر تسجّل أكتر من مصروف مرة واحدة: من شاشة المصروفات افتح «⋯» واختار «أكتر من مصروف»، وبعدها حدّد التاريخ والخزنة مرة، وضيف سطر لكل مصروف ومعاه البند.",
        "en": "You can record several expenses at once: on the Expenses screen open \"⋯\" and choose \"Several expenses\", pick the date and the cashbox once, then add a line "
              "with its category for each expense.",
        "tests": ["expenses.tests_many"],
        "switch": "",
        "screen": "/expenses/",
        "permissions": ["cashboxes.view_expenses", "cashboxes.record_expenses"],
    },
}

OPENING = {"ar": "اللي طلبته اتنفّذ، ومتاح عندك دلوقتي.", "en": "What you asked for is done, and you can use it now."}


def reply(names, lang):
    """The fixed answer for these features. KeyError if this version has no such feature."""

    lang = "en" if lang == "en" else "ar"
    return "\n".join([OPENING[lang], *(FEATURES[name][lang] for name in dict.fromkeys(names))])


def text_id(names, lang):
    return hashlib.sha256(reply(names, lang).encode()).hexdigest()
