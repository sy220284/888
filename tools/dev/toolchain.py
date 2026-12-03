"""Reproducible 888 Linux toolchain built as component artifacts by GitHub Actions."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEV = ROOT / "tools/dev"
VERSIONS = DEV / "toolchain-versions.env"
PROFILES = {"build": ("backend", "frontend"), "full": ("backend", "frontend", "mcp")}
INPUTS = {
    "backend": ("backend/uv.lock", "backend/pyproject.toml"),
    "frontend": ("frontend/pnpm-lock.yaml", "frontend/package.json"),
    "mcp": ("mcp-server/uv.lock", "mcp-server/pyproject.toml"),
}
MAX_ARTIFACT_BYTES = 350 * 1024 * 1024


def components(profile):
    return PROFILES[profile]


def artifact_name(component):
    return f"888-toolchain-{component}-linux-x64"


def artifact_names(component):
    if component == "backend":
        return tuple(f"888-toolchain-backend-part-{i:02}-linux-x64" for i in (1, 2))
    return (artifact_name(component),)


def needed_artifacts(state, profile):
    return [name for component in missing(state, profile) for name in artifact_names(component)]


def identity(component):
    paths = [VERSIONS, Path(__file__).resolve(), *(ROOT / rel for rel in INPUTS[component])]
    if component == "backend":
        paths += sorted((ROOT / "packages").glob("*/pyproject.toml"))
    hashing = hashlib.sha256()
    for path in paths:
        hashing.update(str(path.relative_to(ROOT)).encode() + b"\0" + path.read_bytes() + b"\0")
    return hashing.hexdigest()


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def location(state, component):
    return state / component / identity(component)


def missing(state, profile):
    return [c for c in components(profile) if not location(state, c).is_dir()]


def pack(component, payload, artifacts):
    targets = tuple(artifacts / name for name in artifact_names(component))
    if any(target.exists() for target in targets):
        raise ValueError(f"{component} 产物目录已存在")
    artifacts.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=artifacts, prefix=".pack-") as temp:
        staged = Path(temp)
        archive = staged / "payload.tar.gz"
        with tarfile.open(archive, "w:gz", compresslevel=1) as output:
            output.add(payload, arcname=".")
        size = archive.stat().st_size
        part_size = (size + len(targets) - 1) // len(targets)
        if part_size > MAX_ARTIFACT_BYTES:
            raise ValueError(f"{component} 产物分片超过 350 MiB")
        manifest = json.dumps({
            "schema": 1, "component": component, "platform": "linux-x64",
            "fingerprint": identity(component), "sha256": digest(archive),
            "commit": os.environ.get("GITHUB_SHA"), "parts": len(targets), "size": size,
        }, indent=2) + "\n"
        with archive.open("rb") as source:
            for target in targets:
                part = staged / target.name
                part.mkdir()
                (part / "manifest.json").write_text(manifest)
                with (part / "payload.tar.gz").open("wb") as output:
                    remaining = part_size
                    while remaining and (chunk := source.read(min(remaining, 1024 * 1024))):
                        output.write(chunk)
                        remaining -= len(chunk)
        for target in targets:
            (staged / target.name).rename(target)
    return targets[0]


def install(component, state, artifacts):
    target = location(state, component)
    if target.is_dir():
        return
    directories = [artifacts / name for name in artifact_names(component)]
    manifest = json.loads((directories[0] / "manifest.json").read_text())
    if not isinstance(manifest, dict) or (
        manifest.get("schema"), manifest.get("component"), manifest.get("platform"),
        manifest.get("fingerprint"), manifest.get("parts")
    ) != (1, component, "linux-x64", identity(component), len(directories)):
        raise ValueError(f"{component} 产物与当前平台、版本或依赖锁不匹配")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".install-") as temp:
        staged = Path(temp) / "payload"
        staged.mkdir()
        archive = Path(temp) / "payload.tar.gz"
        with archive.open("w+b") as merged:
            for directory in directories:
                if json.loads((directory / "manifest.json").read_text()) != manifest:
                    raise ValueError(f"{component} 分片不来自同一产物")
                with (directory / "payload.tar.gz").open("rb") as part:
                    if os.fstat(part.fileno()).st_size > MAX_ARTIFACT_BYTES:
                        raise ValueError(f"{component} 分片超过 350 MiB")
                    shutil.copyfileobj(part, merged)
            if merged.tell() != manifest.get("size"):
                raise ValueError(f"{component} 产物 SHA-256 校验失败（长度变化）")
            merged.seek(0)
            if hashlib.file_digest(merged, "sha256").hexdigest() != manifest.get("sha256"):
                raise ValueError(f"{component} 产物 SHA-256 校验失败")
            merged.seek(0)
            with tarfile.open(fileobj=merged, mode="r:gz") as tar:
                tar.extractall(staged, filter="data")
        try:
            staged.rename(target)
        except OSError:
            if not target.is_dir():
                raise


def environment(state, profile, component="backend"):
    backend, frontend = (location(state, c) for c in ("backend", "frontend"))
    python = backend / "python/bin/python3"
    env = os.environ.copy()
    for key in ("VIRTUAL_ENV", "CONDA_PREFIX", "PYTHONHOME", "PYTHONPATH", "UV_PROJECT_ENVIRONMENT"):
        env.pop(key, None)
    env.update({
        "PATH": os.pathsep.join(map(str, (backend / "bin", backend / "python/bin",
                                         frontend / "bin", frontend / "pnpm/bin", env.get("PATH", "")))),
        "UV_PYTHON": str(python), "UV_PYTHON_DOWNLOADS": "never",
        "UV_CACHE_DIR": str(location(state, component) / "uv-cache"), "UV_OFFLINE": "1",
        "npm_config_offline": "true",
        "npm_config_store_dir": str(frontend / "pnpm-store"),
        "TSP_TOOLCHAIN_PROFILE": profile,
    })
    return env


def execute(command, cwd, env):
    subprocess.run(command, cwd=cwd, env=env, check=True)


def check(state, profile):
    unavailable = missing(state, profile)
    errors = []
    if not unavailable:
        env = environment(state, profile)
        versions = dict(line.split("=", 1) for line in VERSIONS.read_text().splitlines() if line)
        for tool, command, exact in (
            ("Python", [env["UV_PYTHON"], "--version"], "Python " + versions["PYTHON_VERSION"]),
            ("uv", [str(location(state, "backend") / "bin/uv"), "--version"], "uv " + versions["UV_VERSION"]),
            ("Node", [str(location(state, "frontend") / "bin/node"), "--version"], "v" + versions["NODE_VERSION"]),
            ("pnpm", [str(location(state, "frontend") / "pnpm/bin/pnpm"), "--version"], versions["PNPM_VERSION"]),
        ):
            try:
                actual = subprocess.check_output(command, env=env, text=True, stderr=subprocess.STDOUT).strip()
                if actual != exact and not (tool == "uv" and actual.startswith(exact + " ")):
                    errors.append(f"{tool}: 需要 {exact}，得到 {actual}")
            except (OSError, subprocess.CalledProcessError) as exc:
                errors.append(f"{tool}: {exc}")
        for component, path in (
            ("backend", "uv-cache"), ("frontend", "pnpm-store"),
            *((("mcp", "uv-cache"),) if profile == "full" else ()),
        ):
            if not (location(state, component) / path).is_dir():
                errors.append(f"{component}: 缺少已安装的 {path}")
    return {
        "status": "missing" if unavailable else ("invalid" if errors else "ready"),
        "profile": profile,
        "missing_artifacts": needed_artifacts(state, profile),
        "errors": errors,
        "optional_host_tools": {name: bool(shutil.which(name)) for name in ("git", "docker", "tesseract")},
    }


def sync(state, profile):
    execute(["uv", "sync", "--offline", "--frozen", "--extra", "dev"], ROOT / "backend",
            environment(state, profile))
    execute(["pnpm", "install", "--offline", "--frozen-lockfile"], ROOT / "frontend",
            environment(state, profile))
    if profile == "full":
        execute(["uv", "sync", "--offline", "--frozen"], ROOT / "mcp-server", environment(state, profile, "mcp"))


def verify(state, profile):
    env = environment(state, profile)
    backend, frontend = ROOT / "backend", ROOT / "frontend"
    execute(["uv", "run", "--no-sync", "tsp", "--help"], backend, env)
    execute(["uv", "run", "--no-sync", "tsp", "engine", "data", "--", "--help"], backend, env)
    execute(["uv", "run", "--no-sync", "pytest", "-q", "tests/test_tsp_cli.py",
             "tests/test_tsp_cli_contract.py", "tests/test_openapi_contract.py"], backend, env)
    execute(["pnpm", "exec", "vitest", "run"], frontend, env)
    execute(["pnpm", "build"], frontend, env)
    if profile == "full":
        execute(["uv", "run", "--no-sync", "python", "-c", "import tsp_mcp_server.server"],
                ROOT / "mcp-server", environment(state, profile, "mcp"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "bootstrap", "check", "status", "env", "sync", "verify", "run", "pack"))
    parser.add_argument("--profile", choices=PROFILES, default="build")
    parser.add_argument("--artifacts-dir", type=Path, default=Path(os.environ.get("DEV888_ARTIFACTS_DIR", ROOT / ".toolchain/artifacts")))
    parser.add_argument("--state-dir", type=Path, default=Path(os.environ.get("DEV888_STATE_DIR", ROOT / ".toolchain/installed")))
    parser.add_argument("--component", choices=INPUTS)
    parser.add_argument("--payload", type=Path)
    raw = list(sys.argv[1:] if argv is None else argv)
    command_tail = []
    if "--" in raw:
        index = raw.index("--")
        raw, command_tail = raw[:index], raw[index + 1:]
    args = parser.parse_args(raw)
    try:
        if platform.system() != "Linux" or platform.machine() not in ("x86_64", "AMD64"):
            raise ValueError("组件仅支持 Linux x86-64 / WSL2 x64；其他平台请用现有原生开发脚本")
        state, artifacts = args.state_dir.resolve(), args.artifacts_dir.resolve()
        if args.command == "pack":
            if not args.component or not args.payload:
                parser.error("pack 需要 --component 和 --payload")
            print(pack(args.component, args.payload.resolve(strict=True), artifacts))
            return 0
        if args.command == "plan":
            print(json.dumps({"profile": args.profile, "missing_artifacts": needed_artifacts(state, args.profile)}))
            return 0
        if args.command == "bootstrap":
            for component in missing(state, args.profile):
                install(component, state, artifacts)
        result = check(state, args.profile)
        if args.command in ("check", "status", "bootstrap") or result["status"] != "ready":
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["status"] == "ready" else 1
        if args.command == "env":
            env = environment(state, args.profile)
            print(json.dumps({k: env[k] for k in ("PATH", "UV_PYTHON", "UV_CACHE_DIR",
                  "UV_PYTHON_DOWNLOADS", "UV_OFFLINE", "npm_config_offline", "npm_config_store_dir")}))
        elif args.command == "sync":
            sync(state, args.profile)
        elif args.command == "verify":
            verify(state, args.profile)
        elif args.command == "run":
            if not command_tail:
                parser.error("run 需要 -- COMMAND")
            execute(command_tail, ROOT, environment(state, args.profile))
        return 0
    except (OSError, ValueError, tarfile.TarError, subprocess.CalledProcessError) as exc:
        print(json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return exc.returncode if isinstance(exc, subprocess.CalledProcessError) else 1


if __name__ == "__main__":
    raise SystemExit(main())
