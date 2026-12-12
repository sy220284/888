"""Deterministic source manifest for local, portable and cached theory results."""
import json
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


def _dependency_roots():
    return {name: Path(import_module(name).__file__).resolve().parent for name in DEPENDENCY_ROOTS}


def algorithm_inputs():
    distributions = {}
    for name in NUMERIC_DISTRIBUTIONS:
        try:
            distributions[name] = version(name)
        except PackageNotFoundError:
            if name != "numba":
                raise
            distributions[name] = "unavailable"
    roots = {"app": Path(__file__).resolve().parents[1], **_dependency_roots()}
    return {"sources": source_manifest(roots), "distributions": distributions}


def algorithm_digest() -> str:
    if getattr(sys, "frozen", False):
        # The archive hides Python sources, but a selected desktop engine
        # can be mounted as real files and must then replace its bundled hashes.
        path = Path(sys._MEIPASS) / "theory-algorithm.json"
        inputs = json.loads(path.read_text(encoding="utf-8"))
        manifest = inputs["sources"]
        if ({name.partition("/")[0] for name in manifest} != {"app", *DEPENDENCY_ROOTS}
                or inputs["distributions"].keys() != set(NUMERIC_DISTRIBUTIONS)):
            raise ValueError("冻结包三理论算法清单不完整")
        mounted = {name: root for name, root in _dependency_roots().items()
                   if (root / "__init__.py").is_file()}
        inputs["sources"] = {
            **{name: digest for name, digest in manifest.items() if name.partition("/")[0] not in mounted},
            **source_manifest(mounted),
        }
    else:
        inputs = algorithm_inputs()

    from tivelo_market_cn.presets import installed_calendar_presets

    rows = [("source:" + name, value) for name, value in inputs["sources"].items()
            if not name.startswith(("app/frontend_static.py", "app/tsp_cli/", "app/watchdog.py",
                                    "app/startup_diagnostics.py", "app/logfile.py"))]
    rows.extend(("calendar:" + p.contents.preset_version, p.version_id) for p in installed_calendar_presets())
    rows.extend(("distribution:" + name, value) for name, value in inputs["distributions"].items())
    digest = sha256()
    for name, value in sorted(rows):
        digest.update(f"{name}\0{value}\n".encode())
    return digest.hexdigest()
