# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import os
import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from bedrock_bench import adapters, bots, config, templates
from bedrock_bench.adapters import falcon
from bedrock_bench.adapters.bdsfamily import Properties
from bedrock_bench.adapters.falcon import FALCON_DIALECT, FalconAdapter
from bedrock_bench.cache import Cache
from bedrock_bench.config import ConfigError
from bedrock_bench.model import Arm, Machine, Placement, RunContext, ThreadInfo
from workloads import WORKLOAD, with_overrides

ROOT = Path(__file__).resolve().parents[2]
LOGS = ROOT / "tests" / "fixtures" / "logs"
VERSION = "1.0.7"


def make_ctx(tmp_path: Path, *, autosave: bool = False, machine: Machine | None = None) -> RunContext:
    workload = with_overrides(WORKLOAD, {"server": {"autosave": autosave}})
    return RunContext(
        run_id="20260101T120000Z-test-r1-abcd",
        run_dir=tmp_path / "run",
        work_dir=tmp_path / "work",
        arm=Arm(id="falcon-test", server="falcon", version=VERSION),
        workload=workload,
        machine=machine or config.default_machine(),
        placement=Placement((0, 1), (2, 3), (2, 3), "normal", "physical"),
    )


@pytest.fixture
def adapter() -> FalconAdapter:
    return FalconAdapter(Arm(id=f"falcon@{VERSION}", server="falcon", version=VERSION), config.default_machine())


@pytest.fixture
def local_adapter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FalconAdapter:
    monkeypatch.setattr(falcon, "host_os", lambda: "linux")
    binary = tmp_path / "FalconServer-linux-x64"
    binary.write_bytes(b"falcon binary")
    arm = Arm(id="falcon-local", server="falcon", version=VERSION, artifact=binary)
    return FalconAdapter(arm, config.default_machine())


def samples() -> list[dict[str, Any]]:
    with open(LOGS / "falcon.toml", "rb") as fh:
        return tomllib.load(fh)["sample"]


class TestContract:
    def test_registered(self) -> None:
        assert adapters.get("falcon") is FalconAdapter
        assert FalconAdapter.class_problems() == []
        assert not FalconAdapter.supports_csg
        assert FalconAdapter.bot_compat_flags == ()

    def test_bots_join_over_nethernet_with_the_current_bot(self, adapter: FalconAdapter) -> None:
        assert adapter.transport == "nethernet"
        assert bots.module_for_protocol(adapter.protocol) == "loadbot"

    def test_dialect_samples(self) -> None:
        for sample in samples():
            level, _, text = FALCON_DIALECT.split(sample["line"])
            role, value = sample["role"], sample.get("value")
            if role == "ready":
                assert FALCON_DIALECT.is_ready(text), sample
            elif role == "version":
                assert FALCON_DIALECT.parse_version(text) == value, sample
            elif role == "player_in_world":
                assert FALCON_DIALECT.player_entered(text) == value, sample
            elif role == "tick":
                assert FALCON_DIALECT.parse_tick(text) == value, sample
            elif role == "level":
                assert level == value, sample
            elif role == "strip":
                assert text == value, sample
            elif role == "not_benign":
                assert level == "error" and not FALCON_DIALECT.is_benign(text), sample
            else:
                raise AssertionError(f"unknown role {role}")

    def test_session_has_no_error_lines(self) -> None:
        lines = (LOGS / "falcon-session.log").read_text(encoding="utf-8").splitlines()
        levels = [FALCON_DIALECT.split(raw)[0] for raw in lines]
        assert "error" not in levels and "fatal" not in levels
        players = [FALCON_DIALECT.player_entered(FALCON_DIALECT.strip(raw)) for raw in lines]
        assert [name for name in players if name] == ["a00", "a01"]

    def test_tick_thread_is_the_first_created(self, adapter: FalconAdapter) -> None:
        threads = [ThreadInfo(415, "FalconServer", created_ns=2_000), ThreadInfo(410, "FalconServer", created_ns=1_000)]
        assert adapter.tick_thread(threads) == 410


class TestCommands:
    def test_vanilla_placement_commands_and_bot_positions(self, adapter: FalconAdapter) -> None:
        assert adapter.cmd_effects("a00")[0] == "effect a00 resistance infinite 255 true"
        assert adapter.cmd_tp("a07", 1280.0, 300, 1920.5) == "tp a07 1280 300 1920.5"
        assert adapter.dialect.tick_cmd == "time query gametime"
        assert adapter.cmd_positions() is None


class TestTemplate:
    def test_keys_each_have_a_reason(self) -> None:
        text = (config.server_dir("falcon") / "server.properties").read_text(encoding="utf-8")
        lines = text.splitlines()
        for index, entry in enumerate(lines):
            if entry and not entry.startswith("#"):
                assert index > 0 and lines[index - 1].startswith("# "), entry
        keys = templates.values("properties", text)
        assert (keys["online-mode"], keys["allow-unofficial-clients"]) == ("false", "true")
        assert "transport" not in keys, "Falcon's only transport is NetherNet"
        assert "max-threads" not in keys, "max-threads stays as shipped"


class TestFetchAndPrepare:
    def test_fetch_local_binary(self, local_adapter: FalconAdapter, tmp_path: Path) -> None:
        cache = Cache(tmp_path / "cache")
        install = local_adapter.fetch(cache)
        assert install.artifacts[0].source == "local"
        assert install.extra["exe"] == "FalconServer"
        assert local_adapter.fetch(cache) == install
        if os.name == "posix":
            assert os.stat(install.root / "FalconServer").st_mode & 0o111

    def test_prepare_renders_properties(self, local_adapter: FalconAdapter, tmp_path: Path) -> None:
        install = local_adapter.fetch(Cache(tmp_path / "cache"))
        ctx = make_ctx(tmp_path)
        layout = local_adapter.prepare(install, ctx)
        props = Properties.load(layout.server_dir / "server.properties")
        expected = {
            "online-mode": "false",
            "allow-unofficial-clients": "true",
            "server-port": str(ctx.machine.port),
            "server-portv6": str(ctx.machine.port + 1),
            "view-distance": "10",
            "tick-distance": "4",
            "max-players": "200",
            "level-name": "bench",
            "level-seed": "20261010",
            "client-side-chunk-generation-enabled": "false",
            "autosave-interval": "0",
        }
        assert {key: props.get(key) for key in expected} == expected
        (written,) = layout.config_files
        assert (written.path, written.created) == ("server.properties", True)
        assert layout.world.fresh and layout.world.generator == "custom"
        assert layout.world.path == layout.server_dir / "worlds" / "bench"
        assert local_adapter.readback(layout) == []
        assert local_adapter.executable(layout).is_file()

    def test_autosave_on_keeps_falcons_interval(self, local_adapter: FalconAdapter, tmp_path: Path) -> None:
        install = local_adapter.fetch(Cache(tmp_path / "cache"))
        layout = local_adapter.prepare(install, make_ctx(tmp_path, autosave=True))
        assert Properties.load(layout.server_dir / "server.properties").get("autosave-interval") == "6000"

    def test_launch(self, local_adapter: FalconAdapter, tmp_path: Path) -> None:
        install = local_adapter.fetch(Cache(tmp_path / "cache"))
        layout = local_adapter.prepare(install, make_ctx(tmp_path))
        spec = local_adapter.launch(layout)
        assert spec.argv == (str(layout.server_dir / "FalconServer"),)
        assert spec.cwd == layout.server_dir
        assert "FALCON_PORT" in spec.env_remove

    def test_windows_binary_name(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(falcon, "host_os", lambda: "windows")
        binary = tmp_path / "FalconServer.exe"
        binary.write_bytes(b"falcon binary")
        arm = Arm(id="falcon-local", server="falcon", version=VERSION, artifact=binary)
        install = FalconAdapter(arm, config.default_machine()).fetch(Cache(tmp_path / "cache"))
        assert install.extra["exe"] == "FalconServer.exe"

    def test_other_platforms_are_refused(self, adapter: FalconAdapter, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(falcon, "host_os", lambda: "darwin")
        with pytest.raises(ConfigError, match="Windows and Linux"):
            _ = adapter.platform

    def test_facts(self, local_adapter: FalconAdapter, tmp_path: Path) -> None:
        install = local_adapter.fetch(Cache(tmp_path / "cache"))
        layout = local_adapter.prepare(install, make_ctx(tmp_path))
        proc = SimpleNamespace(memory_maps=lambda grouped=True: [SimpleNamespace(path="/usr/lib/libc.so.6")])
        facts = local_adapter.facts(layout, proc)  # type: ignore[arg-type]
        assert facts["transport"] == "nethernet"
        assert facts["client_checks"] == "off"
        assert facts["csg_setting"] is False
        assert facts["autosave_interval_ticks"] == "0"


class TestPins:
    def test_both_platforms_are_pinned_with_a_digest(self) -> None:
        entry = config.load_artifacts("falcon").versions[VERSION]
        assert entry.meta["protocol"] == 2225
        for platform in ("windows", "linux"):
            spec = entry.platforms[platform]
            assert spec.url.startswith(f"https://github.com/Falcon-MC/Falcon/releases/download/v{VERSION}/")
            assert spec.sha256 is not None and spec.size
            assert spec.eula is None
