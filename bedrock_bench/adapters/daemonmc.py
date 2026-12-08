# SPDX-License-Identifier: Apache-2.0
"""DaemonMC, a Bedrock server written in C#, run from its single-file release on a pinned .NET runtime.

Fetch: the platform's release file (``DaemonMC.exe`` or ``DaemonMC``) from ``servers/daemonmc/server.toml`` and the
.NET runtime from ``servers/runtimes.toml``.
``servers/daemonmc/BenchHelper.cs`` goes into ``Plugins/``. It adds ``gametime`` (``Server.CurrentTick``),
``positions`` and ``tp`` through ``OnConsoleCommand``, and prints ``Player spawned: <name>`` when a player
has closed its loading screen.

Prepare: ``DaemonMC.yaml`` is rendered from the template of the same name. The release ships no default file, and
DaemonMC fills every key the template leaves out with its built-in default.

Launch: the release file in the run's server directory.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from bedrock_bench import config, fetch
from bedrock_bench.adapters.base import Dialect, format_coord, quote_player
from bedrock_bench.adapters.standalone import (
    SERVER_PART,
    StandaloneServer,
    fetch_runtime,
    parse_helper_positions,
    runtime_platform,
)
from bedrock_bench.config import ConfigError
from bedrock_bench.model import (
    ArtifactRef,
    ArtifactVersion,
    ConfigFile,
    Install,
    LaunchSpec,
    Layout,
    LogLine,
    Override,
    PlayerPos,
    RunContext,
    WorldInfo,
)
from bedrock_bench.provenance import sha256_file

if TYPE_CHECKING:
    import psutil

    from bedrock_bench.cache import Cache

EXE = "DaemonMC.exe" if os.name == "nt" else "DaemonMC"
CONFIG = "DaemonMC.yaml"
HELPER_SOURCE = "BenchHelper.cs"
PLUGINS = "Plugins"
HELPER_FILE = f"{PLUGINS}/{HELPER_SOURCE}"

#: Settings from the user's environment that would change which runtime runs or how it behaves.
DOTNET_ENV_REMOVE = (
    "DOTNET_ROOT_X64",
    "DOTNET_ROLL_FORWARD",
    "DOTNET_ROLL_FORWARD_TO_PRERELEASE",
    "DOTNET_gcServer",
    "DOTNET_GCgen0size",
    "DOTNET_GCHeapHardLimit",
    "DOTNET_GCHeapCount",
    "DOTNET_PROCESSOR_COUNT",
    "DOTNET_TieredCompilation",
    "DOTNET_TieredPGO",
    "DOTNET_ReadyToRun",
    "DOTNET_TC_QuickJitForLoops",
    "COMPlus_gcServer",
    "COMPlus_TieredCompilation",
)

# --------------------------------------------------------------------------------------------------------------------
# Console dialect
# --------------------------------------------------------------------------------------------------------------------

DAEMONMC_PREFIX = re.compile(r"^\[(?P<level>DEBUG|INFO|WARN|ERROR|DUMP)\] ?")
DAEMONMC_DIALECT = Dialect(
    # Printed after the RakNet listener is up and the plugins are loaded.
    ready=re.compile(r"^Type /help to see available commands$"),
    prefix=DAEMONMC_PREFIX,
    level_map={"DEBUG": "debug", "DUMP": "debug", "INFO": "info", "WARN": "warn", "ERROR": "error"},
    benign=(),
    version=re.compile(r"\\_{6}\) (?P<version>\S+)\s*$"),
    player_in_world=re.compile(r"^Player spawned: (?P<player>\S+)$"),
    tick_cmd="gametime",
    tick_re=re.compile(r"^Gametime is (?P<tick>\d+)$"),
    stop_cmd="/shutdown",
)


def fetch_platform_release(
    cache: Cache, server: str, version: str, platform: str, *, artifact: Path | None = None
) -> tuple[Path, ArtifactRef, ArtifactVersion | None]:
    catalog = config.load_artifacts(server)
    entry = catalog.versions.get(version)
    if artifact is not None:
        path, ref = fetch.adopt_local(artifact, cache)
        return path, ref, entry
    if entry is None:
        pinned = ", ".join(sorted(catalog.versions))
        raise ConfigError(f"{server} {version} is not pinned (pinned: {pinned})", file=catalog.path)
    try:
        spec = catalog.get(version, platform)
    except KeyError as exc:
        raise ConfigError(str(exc.args[0]), file=catalog.path) from None
    path, ref = fetch.obtain(spec, cache)
    return path, ref, entry


class DaemonMCAdapter(StandaloneServer):
    name: ClassVar[str] = "daemonmc"
    platforms: ClassVar[frozenset[str]] = frozenset({"windows", "linux"})
    dialect: ClassVar[Dialect] = DAEMONMC_DIALECT
    tick_thread_rule: ClassVar[str] = "name:Server Tick"
    server_file: ClassVar[str] = EXE
    generator: ClassVar[str] = "flat"
    config_templates: ClassVar[tuple[str, ...]] = (CONFIG,)

    # ---- fetch ----------------------------------------------------------------------------------------------------

    def fetch(self, cache: Cache) -> Install:
        platform = runtime_platform()
        release, release_ref, entry = fetch_platform_release(
            cache, self.name, self.arm.version, platform, artifact=self.arm.artifact
        )
        meta = dict(entry.meta) if entry is not None else {}
        runtime = fetch_runtime(cache, self.pinned_runtime(entry), platform)
        helper = self.folder() / HELPER_SOURCE

        def build(tmp: Path) -> None:
            exe = tmp / SERVER_PART / self.server_file
            if os.name == "posix":
                os.chmod(exe, stat.S_IMODE(exe.stat().st_mode) | 0o755)
            (tmp / SERVER_PART / PLUGINS / "SharedLibraries").mkdir(parents=True)
            shutil.copyfile(helper, tmp / SERVER_PART / HELPER_FILE)

        return self.build_install(
            cache,
            release=release,
            release_ref=release_ref,
            runtime=runtime,
            build=build,
            key_parts=(sha256_file(helper),),
            extra={"protocol": meta.get("protocol"), "minecraft": meta.get("minecraft")},
        )

    # ---- prepare --------------------------------------------------------------------------------------------------

    def prepare_world(self, server_dir: Path, ctx: RunContext) -> WorldInfo:
        world = server_dir / "Worlds" / f"{ctx.workload.world.level_name}.mcworld"
        if world.exists():
            raise RuntimeError(f"the fresh server copy already has a world at {world}")
        return WorldInfo(fresh=True, generator=self.generator, path=world)

    def prepare_extra(
        self, server_dir: Path, install: Install, ctx: RunContext, world: WorldInfo
    ) -> tuple[Sequence[Override], Sequence[ConfigFile], Mapping[str, Any]]:
        (server_dir / PLUGINS / "SharedLibraries").mkdir(parents=True, exist_ok=True)
        return (), (), {}

    # ---- launch ---------------------------------------------------------------------------------------------------

    def launch(self, layout: Layout) -> LaunchSpec:
        dotnet_root = self.runtime_path(layout, "dotnet").parent
        return LaunchSpec(
            argv=(str(self.executable(layout)),),
            cwd=layout.server_dir,
            env_set={"DOTNET_ROOT": str(dotnet_root)},
            env_remove=DOTNET_ENV_REMOVE,
        )

    # ---- commands -------------------------------------------------------------------------------------------------

    def cmd_effects(self, player: str) -> list[str]:
        return []

    def cmd_tp(self, player: str, x: float, y: float, z: float) -> str:
        return f"tp {quote_player(player)} {format_coord(x)} {format_coord(y)} {format_coord(z)}"

    def cmd_positions(self) -> str | None:
        return "positions"

    def parse_positions(self, lines: list[LogLine]) -> list[PlayerPos] | None:
        return parse_helper_positions(lines)

    # ---- facts and crashes ----------------------------------------------------------------------------------------

    def facts(self, layout: Layout, proc: psutil.Process) -> dict[str, Any]:
        return {
            "allocator": "dotnet",
            "csg_setting": False,
            "dotnet_runtime": layout.extra.get("runtime"),
            "gc": "workstation, concurrent (.NET default)",
            "compression": "zlib (DaemonMC.yaml)",
            "encryption": "off (DaemonMC default)",
            "difficulty": "none (DaemonMC has no difficulty)",
            "tick_range": 0,
        }

    def crash_artifacts(self, layout: Layout, since_epoch_ms: int) -> list[Path]:
        found = set(super().crash_artifacts(layout, since_epoch_ms))
        cutoff = since_epoch_ms / 1000
        for path in layout.server_dir.glob("CrashDump_*.txt"):
            try:
                if path.stat().st_mtime >= cutoff:
                    found.add(path)
            except OSError:
                continue
        return sorted(found)


__all__ = ["DAEMONMC_DIALECT", "DaemonMCAdapter", "fetch_platform_release"]
