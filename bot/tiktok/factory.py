from ..config import settings
from .base import TikTokProvider
from .simulator import SimulatorProvider

_PROVIDERS: dict[str, type[TikTokProvider]] = {
    "simulator": SimulatorProvider,
}


def get_provider() -> TikTokProvider:
    cls = _PROVIDERS.get(settings.tiktok_provider, SimulatorProvider)
    return cls()
