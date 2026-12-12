"""Print a new key pair for phone notifications.

Run once:  python scripts/generate_vapid_keys.py
Put VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY in Render's environment. Keep the private key secret
and do not paste it into chat or commit it. Changing the keys later signs every device out of notifications.
"""
import base64

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


vapid = Vapid()
vapid.generate_keys()
private = b64(vapid.private_key.private_numbers().private_value.to_bytes(32, "big"))
public = b64(vapid.public_key.public_bytes(
    serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
print(f"VAPID_PUBLIC_KEY={public}")
print(f"VAPID_PRIVATE_KEY={private}")
