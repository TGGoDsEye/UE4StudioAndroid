"""core.smart - smart search (PAK index) + smart unpack (resolver)."""
from .index import PakIndex, Hit, SyncReport          # noqa: F401
from .resolver import Resolver                         # noqa: F401
from .names import pkg_name, normalize_pkg             # noqa: F401
