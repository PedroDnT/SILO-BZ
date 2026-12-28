"""Python client for SILO REST v2.

    from silo_client import SiloClient
    with SiloClient() as silo:
        result = silo.v2.get("prices/latest", ticker="PETR4")
        print(result.meta["tier"], result.data)

Use SILO_TOKEN for signed reads. Named helpers require an exact v2 mapping
and follow gateway cursors. Incomplete results raise SiloTruncated.
"""

from .client import (
    DEFAULT_ANON_KEY,
    DEFAULT_URL,
    KNOWN_CATALOG_VERSION,
    SERVER_ROW_CAP,
    SiloCatalogDrift,
    SiloClient,
    SiloError,
    SiloOverCap,
    SiloRefusals,
    SiloRevisionChanged,
    SiloTimeout,
    SiloTruncated,
)

__version__ = "0.11.0"

__all__ = [
    "SiloClient",
    "SiloError",
    "SiloTruncated",
    "SiloOverCap",
    "SiloRefusals",
    "SiloRevisionChanged",
    "SiloTimeout",
    "SiloCatalogDrift",
    "DEFAULT_ANON_KEY",
    "DEFAULT_URL",
    "SERVER_ROW_CAP",
    "KNOWN_CATALOG_VERSION",
    "__version__",
]
