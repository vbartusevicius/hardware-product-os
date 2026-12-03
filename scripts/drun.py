#!/usr/bin/env python3
"""Unified Docker Compose runner abstracting compose.yaml vs docker-compose.yml, profiles, and entrypoints."""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
from pathlib import Path


def parse_compose(compose_path: Path) -> dict[str, dict[str, object]]:
    """Parse services, profiles, and entrypoints using PyYAML if available, else stdlib subset."""
    text = compose_path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(text)
        raw_services = data.get("services", {}) if isinstance(data, dict) else {}
        services: dict[str, dict[str, object]] = {}
        for name, cfg in raw_services.items():
            if not isinstance(cfg, dict):
                continue
            profs = cfg.get("profiles") or []
            entry = cfg.get("entrypoint") or []
            services[str(name)] = {
                "profiles": [str(p) for p in profs] if isinstance(profs, list) else [str(profs)],
                "entrypoint": [str(e) for e in entry] if isinstance(entry, list) else [str(entry)],
                "image": str(cfg.get("image", "")),
                "platform": str(cfg.get("platform", "")),
            }
        return services
    except ImportError:
        services = {}
        in_services = False
        cur: str | None = None
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].rstrip()
            if not line.strip():
                continue
            indent = len(line) - len(line.lstrip(" "))
            stripped = line.strip()
            if indent == 0:
                in_services = stripped == "services:"
                cur = None
                continue
            if not in_services:
                continue
            if indent == 2 and stripped.endswith(":"):
                cur = stripped[:-1]
                services[cur] = {"profiles": [], "entrypoint": [], "image": "", "platform": ""}
            elif indent == 4 and cur:
                if stripped.startswith("profiles:"):
                    services[cur]["profiles"] = re.findall(r"['\"]([^'\"]+)['\"]", stripped)
                elif stripped.startswith("entrypoint:"):
                    services[cur]["entrypoint"] = re.findall(r"['\"]([^'\"]+)['\"]", stripped)
                elif stripped.startswith("image:"):
                    services[cur]["image"] = stripped.split(":", 1)[1].strip().strip("\"'")
                elif stripped.startswith("platform:"):
                    services[cur]["platform"] = stripped.split(":", 1)[1].strip().strip("\"'")
        return services


def find_compose(project_dir: Path) -> Path:
    for candidate in ("compose.yaml", "docker-compose.yml", "compose.yml", "docker-compose.yaml"):
        path = project_dir / candidate
        if path.is_file():
            return path
    raise FileNotFoundError(f"No compose.yaml or docker-compose.yml found in {project_dir}")


def build_docker_cmd(
    compose_path: Path,
    services: dict[str, dict[str, object]],
    service: str,
    cmd_args: list[str],
    *,
    build_first: bool = False,
) -> list[str]:
    if service not in services:
        avail = ", ".join(sorted(services))
        raise KeyError(f"Unknown service '{service}'. Available: {avail}")

    cfg = services[service]
    profiles = cfg.get("profiles") or []
    entrypoint = cfg.get("entrypoint") or []

    base = ["docker", "compose", "-f", compose_path.name]
    if isinstance(profiles, list) and profiles:
        base.extend(["--profile", str(profiles[0])])

    if build_first:
        return base + ["build", service]

    run_cmd = base + ["run", "--rm", "-T", service]
    if not cmd_args:
        return run_cmd

    if isinstance(entrypoint, list) and len(entrypoint) >= 2 and entrypoint[1] == "-c":
        joined = cmd_args[0] if len(cmd_args) == 1 else " ".join(shlex.quote(a) for a in cmd_args)
        return run_cmd + [joined]

    if isinstance(entrypoint, list) and len(entrypoint) == 1 and entrypoint[0] in ("python", "python3"):
        if cmd_args[0] in ("python", "python3"):
            return run_cmd + cmd_args[1:]
        return run_cmd + cmd_args

    return run_cmd + cmd_args


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Run project commands inside Docker Compose services.")
    parser.add_argument("--project-dir", default=".", help="Repository root containing compose file")
    parser.add_argument("--list", action="store_true", help="List available Docker Compose services")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON for --list")
    parser.add_argument("--build", action="store_true", help="Build the target service image before running")
    parser.add_argument("--dry-run", action="store_true", help="Print resolved docker compose command without running")
    parser.add_argument("service", nargs="?", help="Compose service name (e.g. eda, pcb, cad, lint, cpp-lint)")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="Command arguments to pass to the service")
    args = parser.parse_args(argv)

    project_dir = Path(args.project_dir).resolve()
    try:
        compose_path = find_compose(project_dir)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    services = parse_compose(compose_path)
    if args.list or not args.service:
        if args.as_json:
            print(json.dumps({"compose_file": compose_path.name, "services": services}, indent=2))
        else:
            print(f"Compose file: {compose_path.name}")
            for name, cfg in services.items():
                profs = cfg["profiles"] or ["-"]
                entry = cfg["entrypoint"] or ["<image-default>"]
                print(f"  {name:14s} profiles={profs}  entrypoint={entry}")
        return 0

    cmd_args = args.command
    if cmd_args and cmd_args[0] == "--":
        cmd_args = cmd_args[1:]

    try:
        docker_cmd = build_docker_cmd(compose_path, services, args.service, cmd_args)
    except KeyError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    if args.build:
        build_cmd = build_docker_cmd(compose_path, services, args.service, [], build_first=True)
        if args.dry_run:
            print(" ".join(shlex.quote(c) for c in build_cmd))
        else:
            rc = subprocess.run(build_cmd, cwd=str(project_dir), check=False).returncode
            if rc != 0:
                return rc

    if args.dry_run:
        print(" ".join(shlex.quote(c) for c in docker_cmd))
        return 0

    return subprocess.run(docker_cmd, cwd=str(project_dir), check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
