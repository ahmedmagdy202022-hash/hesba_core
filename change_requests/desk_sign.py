"""HG-160: who approved what. A decision is an Ed25519 signature over the exact ticket, so holding the desk's address and token is
not enough to decide anything. The server keeps PUBLIC keys only (``CHANGE_DESK_KEYS``): it can check a signature and never make one.

A signature proves who held the key, not how carefully they looked. No Django here: ``scripts/change_desk.py`` signs with this file.
"""

import base64
import hashlib
import json

PURPOSES = {"review": "reviewer", "publish": "approver", "replace": "approver", "tested": "tester", "complete": "approver", "read": "approver"}  # what is decided -> which key may decide it
LONGEST = 7 * 24 * 3600
LONGEST_READ = 3600  # a permission to read one request's text is for the work at hand, never a standing one


def statement(purpose, key, expires, facts):
    return b"hesba-change-desk\n" + json.dumps([purpose, key, expires, facts], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def digest(facts):
    """What a person names to say which facts they mean."""

    return hashlib.sha256(json.dumps(facts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def sign(private, purpose, key, expires, facts):
    """``private`` is an Ed25519PrivateKey. Returns what goes in the call."""

    return {"key": key, "expires": expires, "signature": base64.b64encode(private.sign(statement(purpose, key, expires, facts))).decode()}


def reading(client, request, reader):
    """What an approver signs to let ONE role read the text of ONE request of ONE client."""

    return {"client": client, "request": request, "reader": reader}


def read_keys(raw):
    """``{"<id>": {"role": "reviewer"|"approver"|"tester", "public": "<base64, 32 bytes>"}}`` -> {id: (role, bytes)}. ValueError if unsafe."""

    data = json.loads(raw) if raw else {}
    keys = {}
    for name, entry in data.items():
        public = base64.b64decode(entry["public"], validate=True)
        if entry["role"] not in ("reviewer", "approver", "tester") or len(public) != 32:
            raise ValueError("bad key")
        if public in [p for _, p in keys.values()]:
            raise ValueError("one key in two places")
        keys[name] = (entry["role"], public)
    return keys


def check(keys, purpose, envelope, facts, now):
    """The id of the key that signed exactly these facts for this purpose, or None."""

    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if not isinstance(envelope, dict):
        return None
    name, expires, signature = envelope.get("key"), envelope.get("expires"), envelope.get("signature")
    if not isinstance(name, str) or type(expires) is not int or not isinstance(signature, str) or not now < expires <= now + (LONGEST_READ if purpose == "read" else LONGEST):
        return None
    role, public = keys.get(name, (None, b""))
    if role != PURPOSES[purpose]:
        return None
    try:
        Ed25519PublicKey.from_public_bytes(public).verify(base64.b64decode(signature, validate=True), statement(purpose, name, expires, facts))
    except (InvalidSignature, ValueError):
        return None
    return name
