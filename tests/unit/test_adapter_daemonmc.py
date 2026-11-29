# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import os
from pathlib import Path

import pytest

from bedrock_bench import adapters, config
from bedrock_bench.adapters import daemonmc
from bedrock_bench.adapters.daemonmc import DAEMONMC_DIALECT, EXE, HELPER_FILE, DaemonMCAdapter
from bedrock_bench.adapters.standalone import Runtime, yaml_scalars
from bedrock_bench.cache import Cache
from bedrock_bench.model import ArtifactRef, Install, LogLine, Placement, RunContext
from bedrock_bench.provenance import sha256_file
from workloads import WORKLOAD

ROOT = Path(__file__).resolve().parents[2]
LOGS = ROOT / "tests" / "fixtures" / "logs"


def make_adapter() -> DaemonMCAdapter:
    arm = config.arm_from_ref("daemonmc@1.0.47-beta")
    return DaemonMCAdapter(arm, config.default_machine())


def make_ctx(tmp_path: Path, adapter: DaemonMCAdapter) -> RunContext:
    return RunContext(
        run_id="20260101T120000Z-daemonmc-test-r1-abcd",
        run_dir=tmp_path / "run",
        work_dir=tmp_path / "work",
        arm=adapter.arm,
        workload=WORKLOAD,
        machine=adapter.machine,
        placement=Placement((0, 1, 2, 3), (4, 5), (4, 5), "normal", "physical"),
    )


@pytest.fixture
def install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Install:
    exe = tmp_path / "release" / EXE
    exe.parent.mkdir()
    exe.write_bytes(b"MZ fake apphost")
    ref = ArtifactRef(EXE, None, sha256_file(exe), exe.stat().st_size, "local")
    entry = config.load_artifacts("daemonmc").versions["1.0.47-beta"]
    dotnet = "dotnet.exe" if os.name == "nt" else "dotnet"
    runtime = Runtime(
        "dotnet-test",
        tmp_path / "dotnet",
        "0" * 64,
        ArtifactRef("dotnet.zip", None, "1" * 64, 1, "web"),
        {"dotnet": dotnet},
    )
    monkeypatch.setattr(
        daemonmc, "fetch_platform_release", lambda cache, server, version, platform, artifact=None: (exe, ref, entry)
    )
    monkeypatch.setattr(daemonmc, "fetch_runtime", lambda cache, key, platform: runtime)
    return make_adapter().fetch(Cache(tmp_path / "cache"))


def line(raw: str) -> LogLine:
    level, logger, text = DAEMONMC_DIALECT.split(raw)
    return LogLine(t_ns=0, epoch_ms=0, level=level, logger=logger, text=text, raw=raw)


class TestContract:
    def test_registered(self) -> None:
        assert adapters.get("daemonmc") is DaemonMCAdapter
        assert DaemonMCAdapter.class_problems() == []
        assert not DaemonMCAdapter.supports_csg
        assert DaemonMCAdapter.bot_compat_flags == ()

    def test_pins(self) -> None:
        catalog = config.load_artifacts("daemonmc")
        entry = catalog.versions["1.0.47-beta"]
        assert entry.meta["protocol"] == 2225
        assert {"windows", "linux"} <= set(entry.platforms)
        runtimes = config.load_artifacts(config.project_root() / config.RUNTIMES_FILE).versions
        assert entry.meta["runtime"] in runtimes

    def test_session_log(self) -> None:
        texts = [DAEMONMC_DIALECT.strip(raw) for raw in (LOGS / "daemonmc-session.log").read_text("utf-8").splitlines()]
        assert [v for v in map(DAEMONMC_DIALECT.parse_version, texts) if v] == ["1.0.47-beta"]
        assert [t for t in map(DAEMONMC_DIALECT.parse_tick, texts) if t is not None] == [3, 103, 203]
        assert [p for p in map(DAEMONMC_DIALECT.player_entered, texts) if p] == ["a00", "a01"]


class TestCommands:
    def test_commands(self) -> None:
        adapter = make_adapter()
        assert adapter.cmd_effects("a07") == []
        assert adapter.cmd_tp("a07", 5760.5, 300, 1280.5) == "tp a07 5760.5 300 1280.5"
        assert adapter.cmd_positions() == "positions"
        assert adapter.dialect.stop_cmd == "/shutdown"

    def test_positions(self) -> None:
        lines = [
            line("[INFO] positions: 2"),
            line("[INFO] position: a00 1280.00 300.00 1280.00 0"),
            line("[INFO] Gametime is 5"),
            line("[INFO] position: a01 1920.50 300.00 1280.50 0"),
        ]
        positions = make_adapter().parse_positions(lines)
        assert positions is not None
        assert [(p.name, p.x, p.z, p.dim) for p in positions] == [
            ("a00", 1280.0, 1280.0, 0),
            ("a01", 1920.5, 1280.5, 0),
        ]
        assert make_adapter().parse_positions(lines[:2]) is None


class TestInstall:
    def test_install_holds_the_helper(self, install: Install) -> None:
        server = install.root / "server"
        assert (server / HELPER_FILE).read_bytes() == (config.server_dir("daemonmc") / "BenchHelper.cs").read_bytes()
        assert (server / EXE).is_file()

    def test_prepare_renders_the_config(self, tmp_path: Path, install: Install) -> None:
        adapter = make_adapter()
        ctx = make_ctx(tmp_path, adapter)
        layout = adapter.prepare(install, ctx)
        values = yaml_scalars((layout.server_dir / "DaemonMC.yaml").read_text("utf-8"))
        assert values["xboxAuth"] == "false"
        assert values["netherNet"] == "false"
        assert values["port"] == str(ctx.machine.port)
        assert values["drawDistance"] == str(WORKLOAD.server.view_distance)
        assert values["spawnWorld"] == WORKLOAD.world.level_name
        assert (layout.server_dir / "Plugins" / "SharedLibraries").is_dir()
        assert layout.world.path == layout.server_dir / "Worlds" / f"{WORKLOAD.world.level_name}.mcworld"
        assert layout.world.generator == "flat"

        spec = adapter.launch(layout)
        assert spec.argv == (str(layout.server_dir / EXE),)
        assert spec.cwd == layout.server_dir
        assert spec.env_set["DOTNET_ROOT"] == str(tmp_path / "dotnet")
        assert "DOTNET_ROOT_X64" in spec.env_remove

    def test_crash_dumps_are_collected(self, tmp_path: Path, install: Install) -> None:
        adapter = make_adapter()
        layout = adapter.prepare(install, make_ctx(tmp_path, adapter))
        dump = layout.server_dir / "CrashDump_2026_01_01-12_00_00.txt"
        dump.write_text("boom", "utf-8")
        assert dump in adapter.crash_artifacts(layout, 0)
