"""The keys between this app and its controllers. They are ordinary SSH keys (ECDSA P-256).

The private key signs updates. The public key is built into the firmware, together with one extra
public key, usually that of another Home Assistant.
"""

import base64
import hashlib

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

COMMENT = "better-wled"
# What a signature is for, so that one kind can never pass as another.
UPDATE, CONFIGURATION, REVISION = b"BetterWLED-OTA1", b"BetterWLED-CFG1", b"BetterWLED-REV1"


class BadKey(Exception):
    pass


def create() -> str:
    return private_text(ec.generate_private_key(ec.SECP256R1()))


def private_text(key: ec.EllipticCurvePrivateKey, passphrase: str = "") -> str:
    encryption = (
        serialization.BestAvailableEncryption(passphrase.encode())
        if passphrase else serialization.NoEncryption()
    )
    return key.private_bytes(
        Encoding.PEM, serialization.PrivateFormat.OpenSSH, encryption
    ).decode()


def right_kind(key, wanted):
    if not isinstance(key, wanted) or not isinstance(key.curve, ec.SECP256R1):
        raise BadKey("This kind of key does not work. Create one with: ssh-keygen -t ecdsa -b 256")
    return key


def load_private(text: str, passphrase: str = "") -> ec.EllipticCurvePrivateKey:
    data = text.strip().encode() + b"\n"
    if data.startswith((b"ecdsa-", b"ssh-")):
        raise BadKey("This is a public key. Import the private key here.")
    load = (
        serialization.load_ssh_private_key if b"BEGIN OPENSSH" in data
        else serialization.load_pem_private_key
    )
    try:
        key = load(data, passphrase.encode() or None)
    except TypeError:
        raise BadKey(
            "This key has no passphrase. Leave that empty." if passphrase
            else "Enter the passphrase of this key."
        ) from None
    except (ValueError, UnsupportedAlgorithm) as err:
        if "assphrase" in str(err) or "assword" in str(err):
            raise BadKey("Enter the passphrase of this key.") from None
        raise BadKey(
            "This key cannot be opened. Check the passphrase." if passphrase
            else "This is not a private key."
        ) from None
    return right_kind(key, ec.EllipticCurvePrivateKey)


def load_public(text: str) -> ec.EllipticCurvePublicKey:
    if "PRIVATE KEY" in text:
        raise BadKey("This is a private key. Paste the public key here.")
    try:
        key = serialization.load_ssh_public_key(" ".join(text.split()).encode())
    except (ValueError, UnsupportedAlgorithm):
        raise BadKey("This is not a public key. It starts with ecdsa-sha2-nistp256.") from None
    return right_kind(key, ec.EllipticCurvePublicKey)


def public_text(key: ec.EllipticCurvePublicKey) -> str:
    return key.public_bytes(Encoding.OpenSSH, PublicFormat.OpenSSH).decode() + f" {COMMENT}"


def der(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)


def key_id(key: ec.EllipticCurvePublicKey) -> str:
    return hashlib.sha256(der(key)).hexdigest()[:16]


def fingerprint(key: ec.EllipticCurvePublicKey) -> str:
    """As ssh-keygen -l shows it."""
    blob = base64.b64decode(public_text(key).split()[1])
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


def header(keys: list[ec.EllipticCurvePublicKey]) -> str:
    """better_keys.h for the firmware."""
    rows = ", ".join("{" + ",".join(map(str, der(key))) + "}" for key in keys)
    ids = ",".join(f'\\"{key_id(key)}\\"' for key in keys)
    names = ",".join(map(key_id, keys))
    return (f'#pragma once\n#define BETTER_KEYS {{{rows}}}\n#define BETTER_KEY_IDS "{ids}"\n'
            f'#define BETTER_KEY_LIST "{names}"\n')


def sign(key: ec.EllipticCurvePrivateKey, mac: str, challenge: str, content: bytes, purpose: bytes = UPDATE) -> str:
    message = purpose + mac.encode() + challenge.encode() + content
    r, s = decode_dss_signature(key.sign(message, ec.ECDSA(hashes.SHA256())))
    return f"{r:064x}{s:064x}"
