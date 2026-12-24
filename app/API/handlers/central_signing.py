import os
import time
from urllib.parse import urlencode

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jose import jwt

import API.handlers.config as cf
from API.handlers.config import APP_FILES_DIR

SIGNING_KEY_DIR = str(APP_FILES_DIR / "CentralSync")
SIGNING_KEY_FILE = f"{SIGNING_KEY_DIR}/signing_key.pem"
JWT_ALGORITHM = "RS256"
# An optional email's unsubscribe link, checked by Central's /email/unsubscribe (email_prefs.py
# there). Central never takes one as a sign-in.
EMAIL_UNSUBSCRIBE_TYP = "email-unsubscribe"


def _load_or_create_private_key():
    """Generate this LGS's RSA signing keypair on first use (idempotent). The private key never
    leaves this file; only the public key is ever sent to Central (at /register), so Central can
    verify player tokens (§3b) purely by signature — no call back into this LGS required."""
    os.makedirs(SIGNING_KEY_DIR, exist_ok=True)
    if not os.path.exists(SIGNING_KEY_FILE):
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with open(SIGNING_KEY_FILE, "wb") as f:
            f.write(private_key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.PKCS8,
                encryption_algorithm=serialization.NoEncryption(),
            ))
        return private_key
    with open(SIGNING_KEY_FILE, "rb") as f:
        return serialization.load_pem_private_key(f.read(), password=None)


def get_public_key_pem() -> str:
    private_key = _load_or_create_private_key()
    return private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()


def sign_player_token(claims: dict) -> str:
    private_key = _load_or_create_private_key()
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return jwt.encode(claims, private_pem, algorithm=JWT_ALGORITHM)


def verify_player_token(token: str) -> dict:
    """Self-verification: confirms a token was actually signed by this LGS's own key (used by
    the self-service revoke endpoint) — separate from Central's verification, which uses the
    public key registered at /register."""
    public_pem = get_public_key_pem()
    return jwt.decode(token, public_pem, algorithms=[JWT_ALGORITHM])


def unsubscribe_url(player_uuid: str | None) -> str | None:
    """The link in this store's optional emails to Central's unsubscribe page, for one of this
    store's players. The token is signed with this store's key, so Central knows it came from here,
    and it only ever changes this store's copy of the player there; Central then sends the change
    back as a pending player edit. No expiry, since an old email's link has to keep working.
    None while this store isn't connected to Central (or the player has no UUID): the email then
    says where to turn alerts off here instead."""
    settings = cf.load_config("Central-Sync")
    if not player_uuid or not all(settings.get(k) for k in ("enabled", "central_url", "lgs_id", "api_key")):
        return None
    token = sign_player_token({"typ": EMAIL_UNSUBSCRIBE_TYP, "lgsId": settings["lgs_id"],
                               "playerUuid": player_uuid, "iat": int(time.time())})
    return f"{settings['central_url'].rstrip('/')}/email/unsubscribe?{urlencode({'t': token})}"
