"""Deterministic source manifest for local, portable and cached theory results."""
import re
import sys
from hashlib import sha256
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

# Entire package roots are intentional: helper imports below these boundaries
# can change results without touching a top-level theory entry point.
DEPENDENCY_ROOTS = ("chan", "tivelo_backtest", "tivelo_contracts", "tivelo_data", "tivelo_market_cn")
NUMERIC_DISTRIBUTIONS = ("numpy", "numba", "pandas", "polars")


def source_manifest(roots: dict[str, Path]) -> dict[str, str]:
    result = {}
    for namespace, root in sorted(roots.items()):
        for path in sorted(root.rglob("*.py")):
            result[f"{namespace}/{path.relative_to(root).as_posix()}"] = sha256(path.read_bytes()).hexdigest()
    return result


def algorithm_digest() -> str:
    if getattr(sys, "frozen", False):
        # The freezer stores Python modules in an archive, so rglob can
        # see only a subset of the sources present at build time.
        digest_path = Path(sys._MEIPASS) / "theory-algorithm.sha256"
        value = digest_path.read_text(encoding="ascii").strip()
        if not re.fullmatch(r"[0-9a-f]{64}", value):
            raise ValueError("冻结包三理论算法摘要无效")
        return value
    app = Path(__file__).resolve().parents[1]
    roots = {"app": app}
    for package in DEPENDENCY_ROOTS:
        roots[package] = Path(import_module(package).__file__).resolve().parent
    manifest = source_manifest(roots)
    from tivelo_market_cn.presets import installed_calendar_presets
    rows = [("source:" + name,digest) for name,digest in manifest.items()]
    rows.extend(("calendar:" + p.contents.preset_version,p.version_id) for p in installed_calendar_presets())
    for name in NUMERIC_DISTRIBUTIONS:
        try:
            release = version(name)
        except PackageNotFoundError:
            if name != "numba":
                raise
            release = "unavailable"
        rows.append(("distribution:" + name,release))
    digest = sha256()
    for name,value in sorted(rows):
        digest.update(f"{name}\0{value}\n".encode())
    return digest.hexdigest()
