"""Load the integration's pure modules (const, model, api) without Home Assistant installed."""

import sys
import types
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent.parent / "custom_components" / "sunnyportal_battery"
sys.path.insert(0, str(Path(__file__).resolve().parent))

if "sunnyportal_battery" not in sys.modules:
    pkg = types.ModuleType("sunnyportal_battery")
    pkg.__path__ = [str(PKG_DIR)]
    sys.modules["sunnyportal_battery"] = pkg
