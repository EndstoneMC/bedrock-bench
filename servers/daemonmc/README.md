# DaemonMC (`daemonmc`)

[DaemonMC](https://github.com/TeamDeamonMC/DaemonMC) is a Bedrock server written in C# on .NET 10. It shares no code
with Mojang's server and is built for minigames: the core sends worlds and handles players, and gameplay comes from
plugins. There are no mobs, no block ticks, no damage and no hunger. Adapter:
[daemonmc.py](../../bedrock_bench/adapters/daemonmc.py).

| File | |
|---|---|
| `server.toml` | the pinned releases and the `bbench run` default |
| `DaemonMC.yaml` | template of the run's `DaemonMC.yaml` |
| `BenchHelper.cs` | script plugin that adds the console commands below |

## Setup

```shell
bbench fetch daemonmc@1.0.47-beta
```

Fetch downloads the platform's release file (`DaemonMC.exe` on Windows, `DaemonMC` on Linux), a framework-dependent
single-file build, and the .NET runtime pinned in [`servers/runtimes.toml`](../runtimes.toml). No .NET SDK is needed:
DaemonMC compiles `BenchHelper.cs` itself when it starts, with the Roslyn compiler it ships. The install has the
release file, `Plugins/BenchHelper.cs` and an empty `Plugins/SharedLibraries/`, which DaemonMC reads whenever
`Plugins/` exists.

### Adding a release

1. Add the version to `[artifacts]` in [server.toml](server.toml): `protocol` (`Info.ProtocolVersion.Last()` of that
   release), `minecraft`, `runtime`, and a `windows` and a `linux` table with the URL, sha256 and size of each release
   file. GitHub shows the sha256 of every release asset.
2. If the release needs a newer .NET runtime, pin it in [`servers/runtimes.toml`](../runtimes.toml).
3. `bbench fetch daemonmc@<version>` and `bbench smoke configs/smoke.toml daemonmc@<version>`.

## How a run starts

```
DaemonMC.exe
```

- It runs in the run's server directory with `DOTNET_ROOT` set to the pinned runtime, so the apphost uses that
  runtime and not one installed on the machine. Settings that change the runtime's GC, JIT or CPU count
  (`DOTNET_gcServer`, `DOTNET_TieredPGO`, `DOTNET_PROCESSOR_COUNT` and the like) are removed from the environment.
- DaemonMC.exe is the measured process. The tick loop runs on a thread named `Server Tick` (tick thread rule
  `name:Server Tick`). Packets are decoded on the main network thread, which also generates and sends chunks, so the
  tick thread shows only part of the work. Process CPU is the cost measure.
- Tick probe: `gametime` prints `Gametime is N`, `Server.CurrentTick`, which the tick loop advances once for every
  tick it runs, with or without players.
- Positions: `positions` prints `positions: N`, then one `position: <name> <x> <y> <z> <dimension id>` line per
  player in a world.
- The ready line is `Type /help to see available commands`, printed once the RakNet listener is up and the plugins
  are loaded.
- The version is the end of the startup banner's last line, `...\______) 1.0.47-beta`, and must equal the arm's
  version.
- BenchHelper prints `Player spawned: <name>` when DaemonMC raises `OnPlayerJoined`, which it does when the client
  closes its loading screen. DaemonMC itself prints nothing when a player joins.
- Stop: `/shutdown` kicks every player, unloads plugins and worlds, and exits.

### Console commands

DaemonMC's own console commands start with `/`. BenchHelper adds these without one. Replies are logged at info
level; a command that fails says why at error level.

| Command | Reply |
|---|---|
| `gametime` | `Gametime is N` |
| `positions` | `positions: N`, then `position: <name> <x> <y> <z> <dim>` per player |
| `tp <player> <x> <y> <z>` | `Teleported <player> to <x>, <y>, <z>` |
| `/shutdown` | DaemonMC's own: stop the server |

## Configuration changes

[DaemonMC.yaml](DaemonMC.yaml) is the template of the run's `DaemonMC.yaml`. The release ships no default file, so
DaemonMC fills every key the template leaves out with its built-in default.

- The port from the machine profile.
- The server name and offline login (`xboxAuth: false`).
- NetherNet off, so the server opens only the RakNet listener the bots use.
- `compression: zlib`. DaemonMC's default is `none`, but gophertunnel, which the bots are built on, accepts only flate
  and snappy in `NetworkSettings`, so with `none` every bot fails at login. zlib is also what BDS uses.
- The same view distance (`drawDistance`), max players, game mode and world name as every server.

Left at their defaults: no encryption, chunk unloading on, and biomes loaded. DaemonMC listens on every interface, so the first start of a new release on Windows may show a firewall
prompt; allow it, or the bots on 127.0.0.1 still connect when it is dismissed.

## Caveats

- The world is flat: DaemonMC's only generator is `SuperFlat`, so there is no seed to align. Runs are flagged
  `terrain_mismatch`, and chunk work does not compare with servers that generate terrain.
- DaemonMC has no difficulty, simulation distance, mobs or random ticks, so `tick_distance` and `difficulty` in the
  workload have no effect on it.

## Crash files

On a fatal crash of the network thread DaemonMC writes `CrashDump_<time>.txt` into its directory, which the harness
keeps. Console output also goes to `<date>.log` in the same directory.
