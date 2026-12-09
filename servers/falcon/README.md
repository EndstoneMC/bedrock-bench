# Falcon (`falcon`)

[Falcon](https://github.com/Falcon-MC/Falcon) is a Bedrock server written from scratch in C++20, licensed under
LGPL-3.0. It shares no code with Mojang's server: the protocol, world storage, generation and gameplay are its own,
with vanilla behaviour as the reference. Each release ships one self-contained executable per platform, with its game
data built in. Adapter: [falcon.py](../../bedrock_bench/adapters/falcon.py).

| File | |
|---|---|
| `server.toml` | the pinned release binaries and the `bbench run` default |
| `server.properties` | template of the run's `server.properties` |

## Setup

```shell
bbench fetch falcon@1.0.7
```

Fetch downloads the release binary for this platform from GitHub (`FalconServer.exe` on Windows,
`FalconServer-linux-x64` on Linux), checks its size and the sha256 pinned in [server.toml](server.toml), which is the
digest Falcon publishes in the `.sha256` file next to it, and installs it read-only as `FalconServer.exe` or
`FalconServer`. No licence flag is needed. Each run gets a fresh copy with no world folder. To measure a build made
elsewhere, pass it as the arm's artifact with `--artifact`; the run is marked `unpublished_artifact`.

### Adding a version

1. Add the version to `[artifacts]` in [server.toml](server.toml): `protocol`, `transport = "nethernet"`, and for
   each platform the URL, the sha256 from the release's `.sha256` file and the size.
2. `bbench fetch falcon@<version>`, then `loadbot -transport nethernet -decode-errors fail` against it and
   `bbench smoke configs/smoke.toml falcon@<version>`.

## How a run starts

```
FalconServer
```

- It runs in the run's server directory and reads `server.properties` there. With that file present and the console
  a pipe, Falcon's first-start wizard does not run. `FALCON_PORT` is removed from the environment, since it would
  replace `server-port`.
- FalconServer is the measured process. The game loop runs on the main thread, the first thread of the process (tick
  thread rule `first_created`). Chunk generation and the network run on worker threads.
- Transport: Falcon 1.0.7 accepts NetherNet only. Its version table sets `transport = "nethernet"`, so the bots offer
  through Falcon's HTTP signaling endpoint on the game port (TCP) and play over NetherNet (UDP), and the runs are
  flagged `bot_transport_differs`.
- Console lines are BDS's: `[YYYY-MM-DD HH:MM:SS:mmm LEVEL] text`, with the levels `TRACE`, `INFO`, `WARN`, `ERROR`
  and `FATAL`. The ready line is `Server started.`, and the banner's `Version: 1.0.7` must match the arm.
- Tick probe: `time query gametime` prints `Gametime is N`. N is the overworld's time: Falcon adds one on every
  executed tick while the daylight cycle runs, also with no player online, and `time set` changes it. The workload
  never stops the daylight cycle or sets the time, so during a run N counts executed ticks.
- Positions: Falcon has no `querytarget` and no positions command, so the spread uses the positions the bots report.
- A player is in the world at `Player <name> spawned`, which Falcon logs when the client reports it has spawned.
  `Player <name> logged in` comes first.
- Placement uses the vanilla `effect` and `tp` commands, which Falcon answers at info level.

## Configuration changes

[server.properties](server.properties) is the template of the run's `server.properties`. It holds only the keys the
harness sets, each with a one-line reason, and run.json records every key it writes. Falcon writes nothing back into
the file and uses its defaults for every other key.

- Offline login.
- `allow-unofficial-clients=true`: the bots are not the game's client, and with Falcon's client checks on, their
  NetherNet offers are turned away (`NetherNet offer from <id> rejected: client check 2`).
- The machine profile's ports. NetherNet signaling listens on the game port.
- Allow list off, and telemetry off, which is Falcon's default.
- The same view distance, simulation distance, max players, level name, seed, game mode, difficulty and client-side
  generation setting as every server.
- `autosave-interval=0` turns autosave off, as the workload asks; 6000 ticks is Falcon's default.
- `max-threads` (8, as in BDS) and the rest stay as shipped.

## Caveats

- The bots join Falcon over NetherNet and every other server over RakNet. Falcon also pays for DTLS and SCTP, and the
  bots' byte counters stay at 0 on NetherNet.
- Falcon generates terrain itself, so run.json records the generator as `custom`.
- At start Falcon answers NetherNet LAN discovery on UDP 7551 (`NetherNet listening for LAN discovery on port 7551`),
  whatever `enable-lan-visibility` says, so the template leaves that key out.
- At start Falcon reaches Minecraft's online services (`Signed in to signaling service successfully`) and asks GitHub
  once for its latest release. Neither has a switch.
- On Windows, Falcon 1.0.7 does not exit after `stop` while its console input stays open: it saves the world and logs
  `Server stopped.`, then the harness kills it 10 s later and flags the run `unclean_stop`. This comes after the
  measured windows. On Linux it exits with code 0.

## Crash files

Falcon writes no crash files. An error that ends the server is logged at error level (`The server stopped on an
error: ...`). Falcon also copies its console to `server.log` in the server directory, which the harness keeps in
`crash/` when the server dies, exits nonzero or has to be killed at stop.
