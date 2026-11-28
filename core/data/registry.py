"Provider registry for the WebEngine command center."""
from __future__ import annotations
import logging
from core.data.providers.workspace import WorkspaceProvider
from core.data.providers.memory import MemoryProvider
from core.data.providers.schedule import ScheduleProvider
from core.data.providers.reflection import ReflectionProvider
from core.data.providers.system import SystemProvider
from core.data.providers.activity import ActivityProvider
from core.data.providers.mind import MindProvider
from core.data.providers.features import FeaturesProvider
from core.data.providers.earthquake import EarthquakeProvider
log = logging.getLogger(__name__)
class ProviderRegistry:
    def __init__(self) -> None:
        self.providers = []
        self.workspace = None
        self.memory = None
    def build(self) -> None:
        self.workspace = WorkspaceProvider()
        self.memory = MemoryProvider()
        self.mind = MindProvider()
        self.features = FeaturesProvider()
        self.earthquake = EarthquakeProvider()
        self.providers = [self.workspace, self.memory, ScheduleProvider(), ReflectionProvider(), SystemProvider(), ActivityProvider(), self.mind, self.features, self.earthquake]
    def start_all(self) -> None:
        for provider in self.providers: provider.start()
        log.info("Started %d live providers", len(self.providers))
    def stop_all(self) -> None:
        for provider in self.providers: provider.stop()
registry = ProviderRegistry()
