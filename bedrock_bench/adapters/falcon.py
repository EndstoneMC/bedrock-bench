# SPDX-License-Identifier: Apache-2.0
"""Falcon, a Bedrock server written in C++ (https://github.com/Falcon-MC/Falcon), run from its release binary.

Fetch: the release binary for this platform from ``servers/falcon/server.toml``, checked against its sha256 and
installed as ``FalconServer`` (``FalconServer.exe`` on Windows). Falcon is one self-contained executable: its game data
is built in, and it writes its config, worlds and logs in the working directory. See servers/falcon/README.md.

- Config: ``server.properties`` is rendered from the template of the same name in ``servers/falcon/``. Falcon fills in
  every other key itself. With the file present and the console a pipe, its first-start wizard does not run.
- Transport: Falcon no longer accepts RakNet, so its version table sets ``transport = "nethernet"`` and the bots offer
  through Falcon's HTTP signaling endpoint on the game port.
- Console: Falcon prints BDS's log format. ``Server started.`` is the ready line, ``Version: <x>`` the version,
  ``time query gametime`` the tick probe and ``Player <name> spawned`` the in-world signal.
- Falcon has no ``querytarget``, so the spread uses the positions the bots report.
- The game loop runs on the main thread, the first one created.
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from bedrock_bench import config, fetch
from bedrock_bench.adapters.base import Dialect, ServerAdapter, host_os
from bedrock_bench.adapters.bdsfamily import Properties, bds_dialect, detect_allocator, parse_bool
from bedrock_bench.config import ConfigError
from bedrock_bench.model import Install, LaunchSpec, Layout, RunContext, WorldInfo
from bedrock_bench.provenance import sha256_file

if TYPE_CHECKING:
    import psutil

    from bedrock_bench.cache import Cache

PROPERTIES = "server.properties"

#: Falcon's log levels; TRACE is its verbose level.
FALCON_LEVELS: Mapping[str, str] = {
    "TRACE": "debug",
    "INFO": "info",
    "WARN": "warn",
    "ERROR": "error",
    "FATAL": "fatal",
}

#: BDS's line format and banner, Falcon's own player line, and no transport banner to excuse.
FALCON_DIALECT = bds_dialect(
    level_map=FALCON_LEVELS,
    benign=(),
    player_in_world=re.compile(r"^Player (?P<player>\S+) spawned$"),
)


def falcon_platform() -> str:
    """``windows`` or ``linux``: which Falcon build this machine runs."""
    system = host_os()
    if system not in ("windows", "linux"):
        raise ConfigError(f"Falcon is pinned for Windows and Linux only, not for {system}")
    return system


def exe_name(platform: str) -> str:
    return "FalconServer.exe" if platform == "windows" else "FalconServer"


class FalconAdapter(ServerAdapter):
    name: ClassVar[str] = "falcon"
    platforms: ClassVar[frozenset[str]] = frozenset({"windows", "linux"})
    dialect: ClassVar[Dialect] = FALCON_DIALECT
    tick_thread_rule: ClassVar[str] = "first_created"
    crash_paths: ClassVar[tuple[str, ...]] = ("server.log",)

    @property
    def platform(self) -> str:
        return falcon_platform()

    # ---- fetch ----------------------------------------------------------------------------------------------------

    def fetch(self, cache: Cache) -> Install:
        """The pinned release binary for this platform, or a local one given as the arm's artifact."""
        platform = self.platform
        if self.arm.artifact is not None:
            binary, ref = fetch.adopt_local(self.arm.artifact, cache)
        else:
            catalog = config.load_artifacts(self.name)
            try:
                spec = catalog.get(self.arm.version, platform)
            except KeyError as exc:
                raise ConfigError(str(exc.args[0]), file=catalog.path) from None
            binary, ref = fetch.obtain(spec, cache)
        exe = exe_name(platform)
        root = cache.install_dir(self.name, self.arm.version, platform, ref.sha256)

        def install(tmp: Path) -> None:
            shutil.copyfile(binary, tmp / exe)
            if os.name == "posix":
                os.chmod(tmp / exe, 0o755)

        tree = fetch.ensure_install(cache, root, install)
        return Install(
            root=root,
            tree_sha256=tree,
            artifacts=(ref,),
            extra={"exe": exe, "exe_sha256": sha256_file(root / exe), "platform": platform},
        )

    # ---- prepare and launch ---------------------------------------------------------------------------------------

    def prepare(self, install: Install, ctx: RunContext) -> Layout:
        server_dir = ctx.work_dir
        fetch.copy_install(install.root, server_dir)
        exe_rel = install.extra["exe"]
        exe_sha256 = sha256_file(server_dir / exe_rel)
        if exe_sha256 != install.extra["exe_sha256"]:
            raise fetch.FetchError(f"the fresh copy of {exe_rel} does not match the verified install")
        level_dir = server_dir / "worlds" / ctx.workload.world.level_name
        if level_dir.exists():
            raise RuntimeError(f"the fresh server copy already has a world at {level_dir}")
        properties = self.write_config(server_dir, PROPERTIES, ctx)
        return Layout(
            server_dir=server_dir,
            config_files=(properties,),
            world=WorldInfo(fresh=True, generator="custom", path=level_dir),
            extra={"exe": exe_rel, "exe_sha256": exe_sha256},
        )

    def launch(self, layout: Layout) -> LaunchSpec:
        # FALCON_PORT would replace server-port
        return LaunchSpec(argv=(str(self.executable(layout)),), cwd=layout.server_dir, env_remove=("FALCON_PORT",))

    def executable(self, layout: Layout) -> Path:
        """The Falcon binary in the run's copy; its sha256 is checked before and after the run."""
        return layout.server_dir / layout.extra["exe"]

    # ---- facts ----------------------------------------------------------------------------------------------------

    def facts(self, layout: Layout, proc: psutil.Process) -> dict[str, Any]:
        props = Properties.load(layout.server_dir / PROPERTIES)
        return {
            "allocator": detect_allocator(proc),
            "csg_setting": parse_bool(props.get("client-side-chunk-generation-enabled")),
            "max_threads": props.get("max-threads"),
            "transport": props.get("transport") or "nethernet",
            "client_checks": "off" if parse_bool(props.get("allow-unofficial-clients")) else "on",
            "autosave_interval_ticks": props.get("autosave-interval"),
        }


__all__ = ["FALCON_DIALECT", "FalconAdapter", "exe_name", "falcon_platform"]
