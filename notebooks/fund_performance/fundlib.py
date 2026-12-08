"""The fund performance code moved to src/fund_performance/fundlib.py (#1286
step 4), so the monthly job and these notebooks run the same method. This shim
keeps `import fundlib as fl` working from this folder."""
import importlib
import sys
from pathlib import Path

_root = str(Path(__file__).resolve().parents[2])
if _root not in sys.path:
    sys.path.insert(0, _root)
sys.modules[__name__] = importlib.import_module("src.fund_performance.fundlib")
