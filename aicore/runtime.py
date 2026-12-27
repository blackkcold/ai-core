"""In-process AI Core entry point for trusted Python applications."""

from __future__ import annotations

from collections.abc import Iterator
from threading import Event
from uuid import uuid4

from . import images
from .llm import ChatGateway
from .search import SearchRouter
from .settings import Settings
from .store import Store
from .transport import Transport


def new_session_id() -> str:
    """Create one opaque ID per conversation; keep it for subsequent turns."""
    return str(uuid4())


class Core:
    """Reuse one instance and durable state database per host application.

    This interface is not an authentication boundary. Use HTTP/MCP for callers
    your application does not trust. Close streams before closing the runtime.
    """

    def __init__(self, settings: Settings | None = None, *,
                 store: Store | None = None, transport: Transport | None = None,
                 image_daily_limit: int = 0):
        self._image_limit = image_daily_limit
        settings = settings if settings is not None else Settings()
        self._owns_store = store is None
        self._store = store if store is not None else Store(settings.state_db)
        self._search = SearchRouter(settings, self._store, transport)
        self._gateway = ChatGateway(
            self._store, transport, timeout=max(settings.timeout_seconds, 60),
            daily_limit=settings.llm_daily_limit,
            capture_openrouter_usage=settings.capture_openrouter_usage,
            free_cloud_daily_limit=settings.free_cloud_daily_limit,
            command_code_enabled=settings.command_code_enabled,
        )

    @staticmethod
    def image_capabilities() -> dict:
        """Describe the reviewed image adapter offline, independent of chat."""
        return images.capabilities()

    def generate_image(self, request: images.ImageRequest, *, approved: bool = False,
                       free_only: bool = True, timeout: int = 120,
                       cancel: Event | None = None) -> images.ImageResult:
        """Submit only the reviewed request. No automatic tool execution."""
        return images.generate(request, store=self._store, transport=self._gateway.transport,
                               daily_limit=self._image_limit, approved=approved,
                               free_only=free_only, timeout=timeout, cancel=cancel)

    def search(self, request: dict, *, tenant: str = "local") -> dict:
        """Run the same budgeted retrieval as web_search."""
        return self._search.search(request, tenant)

    def search_events(self, request: dict, *, tenant: str = "local",
                      cancel: Event | None = None) -> Iterator[dict]:
        """Consume through result/error, or close early to stop dispatching."""
        return self._search.events(request, tenant, cancel=cancel)

    def chat(self, request: dict) -> dict:
        """Return one normalized completion. Returned tool calls are inert."""
        return self._gateway.chat(request)

    def stream(self, request: dict) -> Iterator[dict]:
        """Iterate normalized chunks. Close the iterator if stopping early."""
        return self._gateway.stream(request)

    def models(self, provider: str, *, refresh: bool = False,
               region: str | None = None) -> dict:
        """List models using the same provider discovery/cache as the service."""
        return self._gateway.models.list(provider, refresh=refresh, region=region)

    def close(self) -> None:
        if self._owns_store:
            self._store.close()
            self._owns_store = False

    def __enter__(self) -> Core:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
