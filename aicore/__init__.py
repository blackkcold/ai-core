"""AI Core: shared, opt-in model and search integration primitives."""

__version__ = "1.19.0"

from .registry import get_provider, list_providers
from .settings import Settings
from .runtime import Core, new_session_id

__all__ = ["Core", "Settings", "new_session_id", "get_provider", "list_providers", "__version__"]
