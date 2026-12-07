from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional
from playwright.async_api import BrowserContext, Page

from app.db.models.account import Account
from app.db.models.proxy import Proxy

class BrowserProvider(ABC):
    """
    Abstract Base Class for Antidetect Browser Providers (Patchright Chromium Engine).
    Designed to allow plugging commercial antidetect engines in the future without changing business logic.
    """

    @abstractmethod
    async def launch_context(
        self,
        account: Account,
        proxy: Optional[Proxy] = None,
        headless: bool = False,
        window_bounds: Optional[Dict[str, int]] = None
    ) -> BrowserContext:
        """Launches a persistent browser context with account's fixed fingerprint and proxy."""
        pass

    @abstractmethod
    async def close_context(self) -> None:
        """Safely closes the browser context."""
        pass

    @abstractmethod
    async def get_cookies(self) -> List[Dict[str, Any]]:
        """Retrieves all current cookies from the browser context."""
        pass

    @abstractmethod
    async def inject_cookies(self, cookies: List[Dict[str, Any]]) -> None:
        """Injects normalized cookies into the browser context."""
        pass
