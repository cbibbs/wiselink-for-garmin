"""Error categories. The category string is the only error detail that may
appear in alerts and logs (SPEC section 7)."""


class WiseLinkError(Exception):
    """Base error. ``category`` is a fixed, non-sensitive identifier."""

    category = "internal_error"

    def __init__(self, message: str = "", *, category: str | None = None) -> None:
        super().__init__(message or self.category)
        if category:
            self.category = category


class ConfigError(WiseLinkError):
    category = "config_invalid"


class SecretStoreError(WiseLinkError):
    category = "secret_store_error"


class DecryptError(WiseLinkError):
    category = "decrypt_failed"


class WyzeAuthError(WiseLinkError):
    category = "wyze_auth_expired"


class WyzeFetchError(WiseLinkError):
    category = "wyze_fetch_failed"


class GarminAuthError(WiseLinkError):
    category = "garmin_auth_expired"


class GarminUploadError(WiseLinkError):
    category = "garmin_upload_failed"


class GarminQueryError(WiseLinkError):
    category = "garmin_query_failed"


class LedgerError(WiseLinkError):
    category = "ledger_error"


class RelayStaleError(WiseLinkError):
    category = "relay_stale"


class RelayNotConfiguredError(WiseLinkError):
    category = "relay_not_configured"
