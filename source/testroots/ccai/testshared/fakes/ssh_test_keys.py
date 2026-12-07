"""
    .. module:: ssh_test_keys
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Client key pairs for the interop SSH tests, written as OpenSSH private key files that both SSH
               backends load (W12 P2).

    The keys are generated with ``cryptography`` once per process and type; :func:`write_client_key` writes one into
    a test's private directory, optionally encrypted with a passphrase.  The private key text never goes into a
    message or a log.
"""

from typing import Dict, Optional, Tuple

import os
import threading

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

# The key types the tests use, by label.
CLIENT_KEY_TYPES = ("ed25519", "ecdsa", "rsa")

_KEYS: Dict[str, object] = {}
_KEYS_LOCK = threading.Lock()


def _generate(label: str):
    if label == "ed25519":
        rtnval = ed25519.Ed25519PrivateKey.generate()
    elif label == "ecdsa":
        rtnval = ec.generate_private_key(ec.SECP256R1())
    elif label == "rsa":
        rtnval = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    else:
        raise ValueError("Unknown test key type {!r}; use one of {}.".format(label, CLIENT_KEY_TYPES))
    return rtnval


def client_private_key(label: str):
    """
        :param label: One of :data:`CLIENT_KEY_TYPES`.

        :returns: The ``cryptography`` private key of that type, generated once per process.
    """
    with _KEYS_LOCK:
        key = _KEYS.get(label, None)
        if key is None:
            key = _generate(label)
            _KEYS[label] = key
    return key


def private_key_text(label: str, passphrase: Optional[str] = None) -> str:
    """
        :param label: One of :data:`CLIENT_KEY_TYPES`.
        :param passphrase: Encrypts the key when given.

        :returns: The private key in OpenSSH format.
    """
    key = client_private_key(label)
    encryption = serialization.NoEncryption()
    if passphrase is not None:
        encryption = serialization.BestAvailableEncryption(passphrase.encode("utf-8"))
    data = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, encryption)
    rtnval = data.decode("ascii")
    return rtnval


def public_key_line(label: str, comment: str = "ccai-interop-test") -> str:
    """
        :param label: One of :data:`CLIENT_KEY_TYPES`.
        :param comment: The comment field.

        :returns: The authorized_keys line of the key.
    """
    key = client_private_key(label)
    data = key.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
    rtnval = "{} {}".format(data.decode("ascii"), comment)
    return rtnval


def write_client_key(directory: str, label: str, passphrase: Optional[str] = None) -> Tuple[str, str]:
    """
        Writes a private key file (mode 0600) and its '.pub' file.

        :param directory: The directory to write into.
        :param label: One of :data:`CLIENT_KEY_TYPES`.
        :param passphrase: Encrypts the key when given.

        :returns: The private key path and the authorized_keys line.
    """
    suffix = "_enc" if passphrase is not None else ""
    path = os.path.join(directory, "id_{}{}".format(label, suffix))
    with open(path, "w", encoding="ascii") as key_file:
        key_file.write(private_key_text(label, passphrase))
    if os.name != "nt":
        os.chmod(path, 0o600)
    line = public_key_line(label)
    with open(path + ".pub", "w", encoding="ascii") as pub_file:
        pub_file.write(line + "\n")
    return path, line
