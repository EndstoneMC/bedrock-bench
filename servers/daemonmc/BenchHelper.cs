// SPDX-License-Identifier: Apache-2.0
//
// bedrock-bench helper for DaemonMC, loaded as a script plugin from Plugins/
//
//   gametime                 Server.CurrentTick, which advances once per executed tick
//   positions                position: <name> <x> <y> <z> <dimension> per player
//   tp <player> <x> <y> <z>  Teleport <player> to <x>, <y>, <z>
//
//   on join                  Player spawned: <name>, once the client has closed its loading screen.

using System.Globalization;
using System.Numerics;
using DaemonMC;
using DaemonMC.Plugin;
using DaemonMC.Plugin.Events;
using DaemonMC.Utils.Text;

[PluginInfo("BenchHelper", "1.0.0")]
public class BenchHelper : Plugin
{
    private static readonly CultureInfo Inv = CultureInfo.InvariantCulture;

    public override void OnLoad()
    {
        Log.info("[BenchHelper] loaded: gametime, positions, tp");
    }

    public override void OnPlayerJoined(PlayerJoinedEvent ev)
    {
        Log.info($"Player spawned: {ev.GetPlayer().Username}");
    }

    public override void OnConsoleCommand(ConsoleCommandEvent ev)
    {
        var args = ev.GetArgs();
        if (args.Length == 0) return;

        switch (args[0])
        {
            case "gametime":
                ev.Cancel();
                Log.info($"Gametime is {Server.CurrentTick}");
                break;
            case "positions":
                ev.Cancel();
                Positions();
                break;
            case "tp":
                ev.Cancel();
                Teleport(args);
                break;
        }
    }

    private static Player[] Players()
    {
        for (var attempt = 0; ; attempt++)
        {
            try
            {
                return Server.OnlinePlayers.Values.Where(p => p.CurrentWorld != null).ToArray();
            }
            catch (InvalidOperationException) when (attempt < 10)
            {
                Thread.Sleep(1);
            }
        }
    }

    private static void Positions()
    {
        var players = Players();
        var lines = new List<string>(players.Length + 1) { $"positions: {players.Length}" };
        foreach (var player in players)
        {
            var pos = player.Position;
            lines.Add(string.Format(Inv, "position: {0} {1:F2} {2:F2} {3:F2} {4}", player.Username, pos.X, pos.Y, pos.Z, (int)player.Dimension));
        }
        foreach (var line in lines)
        {
            Log.info(line);
        }
    }

    private static void Teleport(string[] args)
    {
        if (args.Length != 5
            || !float.TryParse(args[2], NumberStyles.Float, Inv, out var x)
            || !float.TryParse(args[3], NumberStyles.Float, Inv, out var y)
            || !float.TryParse(args[4], NumberStyles.Float, Inv, out var z))
        {
            Log.error("Usage: tp <player> <x> <y> <z>");
            return;
        }

        var player = Players().FirstOrDefault(p => string.Equals(p.Username, args[1], StringComparison.OrdinalIgnoreCase));
        if (player == null)
        {
            Log.error($"No player named {args[1]} is in a world");
            return;
        }

        player.Teleport(new Vector3(x, y, z));
        Log.info(string.Format(Inv, "Teleported {0} to {1}, {2}, {3}", player.Username, x, y, z));
    }
}
