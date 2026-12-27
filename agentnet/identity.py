"""Keys and signatures. An agent's ID is derived from its public key, so it cannot be claimed
by anyone who does not hold the matching private key."""

import hashlib
import json
import secrets
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey


def canonical(data) -> bytes:
    """The one byte representation of `data` that gets signed or hashed."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def is_plain(data) -> bool:
    """Does it come back the same after being saved? If not, a saved copy could never be checked."""
    try:
        return json.loads(canonical(data)) == data
    except (ValueError, TypeError, RecursionError):
        return False


class KeyPair:
    def __init__(self, private_hex: str | None = None):
        """A new key pair, or one that was saved earlier."""
        self._private = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(private_hex)) if private_hex else Ed25519PrivateKey.generate()
        self.public = self._private.public_key().public_bytes_raw().hex()

    def private_hex(self) -> str:
        """Secret. Only `memory.py` may ask for this."""
        return self._private.private_bytes_raw().hex()

    def sign(self, data) -> str:
        return self._private.sign(canonical(data)).hex()


def verify(public_hex: str, data, signature_hex: str) -> bool:
    try:
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_hex))
        key.verify(bytes.fromhex(signature_hex), canonical(data))
        return True
    except (InvalidSignature, ValueError, TypeError, RecursionError):
        return False


def id_from_key(public_hex: str) -> str:
    return "agent-" + hashlib.sha256(bytes.fromhex(public_hex)).hexdigest()[:12]


@dataclass(frozen=True)
class Envelope:
    """One signed request. `why` is signed too, and the log keeps the whole message, so an agent cannot later
    deny its reason. `python -m agentnet verify` checks this in a saved log."""

    sender: str
    action: str
    body: dict
    why: str
    nonce: str
    signature: str = ""

    def unsigned(self) -> dict:
        return {"sender": self.sender, "action": self.action, "body": self.body,
                "why": self.why, "nonce": self.nonce}


def seal(keys: KeyPair, sender: str, action: str, body: dict, why: str) -> Envelope:
    draft = Envelope(sender, action, body, why, secrets.token_hex(8))
    return Envelope(**draft.unsigned(), signature=keys.sign(draft.unsigned()))
