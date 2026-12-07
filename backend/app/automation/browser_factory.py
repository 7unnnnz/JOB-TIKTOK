from app.automation.browser_provider import BrowserProvider
from app.automation.camoufox_adapter import CamoufoxCppAdapter
from app.automation.patchright_adapter import PatchrightAdapter


def get_browser_provider(engine: str = "PATCHRIGHT") -> BrowserProvider:
    """
    Factory returning the requested Antidetect browser engine.
    - 'CAMOUFOX_CPP': C++-patched Firefox Antidetect engine (Camoufox).
    - 'PATCHRIGHT' / 'CAMOUFOX' (legacy alias): Patchright Chromium Stealth Engine.
    """
    if str(engine or "").upper() == "CAMOUFOX_CPP":
        return CamoufoxCppAdapter()
    return PatchrightAdapter()
