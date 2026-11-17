"""
Phase 9.4: Exness Ed25519 Cryptographic Request Signing & Authentication.
Strictly read-only implementation following official Exness Trader API specifications.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import time
from typing import Any, Dict, Optional, Union

# Handle cryptography import with system-level fallback if not directly in virtualenv
try:
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from cryptography.hazmat.primitives import serialization
except ImportError:
    import sys
    if "/usr/lib/python3/dist-packages" not in sys.path:
        sys.path.append("/usr/lib/python3/dist-packages")
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from cryptography.hazmat.primitives import serialization

logger = logging.getLogger(__name__)

EMPTY_BODY_HASH = "47DEQpj8HBSa-_TImW-5JCeuQeRkm5NMpJWZG3hSuFU"


def base64url_encode(data: bytes) -> str:
    """Encode bytes to unpadded base64url string."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("utf-8")


class ExnessAuthenticationError(ValueError):
    """Raised when an Exness API key or private signing key is invalid or malformed."""
    pass


class ExnessSigner:
    """
    Ed25519 cryptographic signer for Exness Trader API requests.
    Enforces sign version 1, exact path/query signing, fresh timestamping,
    and SHA-256 body hashing. Never prints or logs private keys.
    """

    def __init__(self, api_key: str, private_key: Union[str, bytes]):
        if not api_key or not isinstance(api_key, str) or not api_key.strip():
            raise ExnessAuthenticationError("EXN_API_KEY must be a non-empty string.")
        
        self.api_key = api_key.strip()
        self._private_key: ed25519.Ed25519PrivateKey = self._load_private_key(private_key)

    def _load_private_key(self, key_input: Union[str, bytes]) -> ed25519.Ed25519PrivateKey:
        """
        Parses and validates the Ed25519 private key.
        Supports:
        - 128-hex character Exness generated key (64 bytes: 32-byte seed + 32-byte pubkey).
        - 64-hex character seed (32 bytes).
        - 64-byte raw binary key.
        - 32-byte raw binary seed.
        - Unencrypted PKCS#8 PEM string or bytes.
        """
        try:
            if isinstance(key_input, str):
                cleaned = key_input.strip()
                if cleaned.startswith("-----BEGIN"):
                    # PEM format
                    return serialization.load_pem_private_key(cleaned.encode("utf-8"), password=None)
                
                # Try hex decoding
                try:
                    raw_bytes = binascii.unhexlify(cleaned)
                except binascii.Error as e:
                    raise ExnessAuthenticationError(f"Private key is neither valid PEM nor valid hexadecimal: {e}")
            elif isinstance(key_input, bytes):
                if key_input.strip().startswith(b"-----BEGIN"):
                    return serialization.load_pem_private_key(key_input.strip(), password=None)
                raw_bytes = key_input
            else:
                raise ExnessAuthenticationError("Private key must be a string or bytes.")

            if len(raw_bytes) == 64:
                # 64-byte format: 32-byte seed followed by 32-byte public key
                seed = raw_bytes[:32]
                expected_pub = raw_bytes[32:]
                priv = ed25519.Ed25519PrivateKey.from_private_bytes(seed)
                derived_pub = priv.public_key().public_bytes(
                    encoding=serialization.Encoding.Raw,
                    format=serialization.PublicFormat.Raw,
                )
                if derived_pub != expected_pub:
                    raise ExnessAuthenticationError(
                        "Ed25519 private key consistency validation failed: derived public key does not match supplied public key bytes."
                    )
                return priv

            elif len(raw_bytes) == 32:
                # 32-byte raw seed
                return ed25519.Ed25519PrivateKey.from_private_bytes(raw_bytes)
            else:
                raise ExnessAuthenticationError(
                    f"Invalid Ed25519 key length: expected 32 or 64 bytes (64 or 128 hex chars), got {len(raw_bytes)} bytes."
                )

        except Exception as e:
            if isinstance(e, ExnessAuthenticationError):
                raise
            raise ExnessAuthenticationError(f"Failed to load Ed25519 private key: {e}") from e

    def compute_body_hash(self, body: Union[bytes, str] = b"") -> str:
        """Compute unpadded base64url SHA-256 hash of the request body."""
        if not body:
            return EMPTY_BODY_HASH
        if isinstance(body, str):
            body_bytes = body.encode("utf-8")
        else:
            body_bytes = body
        digest = hashlib.sha256(body_bytes).digest()
        return base64url_encode(digest)

    def sign_request(
        self,
        method: str,
        path_with_query: str,
        body: Union[bytes, str] = b"",
        timestamp: Optional[int] = None,
    ) -> Dict[str, str]:
        """
        Generate official Exness signed HTTP request headers.
        Signs the exact path and query string as transmitted.
        """
        ts = timestamp if timestamp is not None else int(time.time() * 1000)
        body_hash = self.compute_body_hash(body)
        
        # Build canonical payload dictionary
        payload: Dict[str, Any] = {
            "api_key": self.api_key,
            "idempotency_key": "",
            "timestamp": ts,
            "sign_version": 1,
            "method": method.upper(),
            "path": path_with_query,
            "body_hash": body_hash,
        }

        # Serialize to compact JSON bytes (separators: ',' and ':')
        payload_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        
        # EXN-DATA: base64url-encoded payload without padding
        exn_data = base64url_encode(payload_bytes)

        # EXN-SIGN: Ed25519 signature of the payload bytes, base64url-encoded without padding
        sig_bytes = self._private_key.sign(payload_bytes)
        exn_sign = base64url_encode(sig_bytes)

        headers: Dict[str, str] = {
            "EXN-API-KEY": self.api_key,
            "EXN-IDEMPOTENCY-KEY": "",
            "EXN-TIMESTAMP": str(ts),
            "EXN-SIGN-VERSION": "1",
            "EXN-DATA": exn_data,
            "EXN-SIGN": exn_sign,
            "Accept": "application/json",
        }
        return headers

    def __repr__(self) -> str:
        """Sanitized representation preventing secret disclosure."""
        masked_key = self.api_key[:8] + "..." if len(self.api_key) > 8 else "***"
        return f"<ExnessSigner api_key='{masked_key}'>"

    def __str__(self) -> str:
        return self.__repr__()
