"""API Guardian middleware for FastAPI and Starlette."""

from ._version import __version__
from .client import shutdown, stats
from .middleware import GuardianMiddleware

__all__ = ["GuardianMiddleware", "__version__", "shutdown", "stats"]
