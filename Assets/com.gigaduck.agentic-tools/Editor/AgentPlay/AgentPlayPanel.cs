using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

namespace Gigaduck.AgenticTools
{
    /// <summary>Local policy used by the Agent Play panel and the Fast Play MCP entry point.</summary>
    public static class AgentPlayPolicy
    {
        internal static string Home => Path.Combine(AgenticToolsPackage.ProjectRoot, "Builds", "AgentPlay");

        // Match agentplay_schedule.shared_home for standard linked Git worktrees.
        internal static string Room
        {
            get
            {
                string root = AgenticToolsPackage.ProjectRoot;
                string git = Path.Combine(root, ".git");
                if (File.Exists(git))
                {
                    string line = File.ReadAllText(git).Trim();
                    if (line.StartsWith("gitdir:", StringComparison.Ordinal))
                    {
                        string admin = Path.Combine(root, line.Substring(7).Trim());
                        string link = Path.Combine(admin, "commondir");
                        if (File.Exists(link))
                        {
                            string common = Path.GetFullPath(Path.Combine(admin, File.ReadAllText(link).Trim()));
                            if (Path.GetFileName(common) == ".git") root = Path.GetDirectoryName(common);
                        }
                    }
                }
                return Path.Combine(root, "Builds", "AgentPlay", "_room");
            }
        }

        internal static string Settings => Path.Combine(Room, "settings.json");

        internal static JsonObject Read(string file)
        {
            try
            {
                using var stream = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
                using var reader = new StreamReader(stream);
                return AgenticJson.Parse(reader.ReadToEnd()) as JsonObject ?? throw new FormatException("Invalid " + file);
            }
            catch (FileNotFoundException) { return new JsonObject(); }
            catch (DirectoryNotFoundException) { return new JsonObject(); }
        }

        internal static void Save(string path, JsonObject settings)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            string temp = path + "." + Guid.NewGuid().ToString("N");
            try
            {
                File.WriteAllText(temp, AgenticJson.Write(settings));
                // Same byte as agentplay_room.locked. Never block the UI on a wedged reader.
                using var gate = new FileStream(Path.ChangeExtension(path, "lock"), FileMode.OpenOrCreate,
                    FileAccess.ReadWrite, FileShare.ReadWrite);
                for (int attempt = 0; ; attempt++)
                {
                    try { gate.Lock(0, 1); break; }
                    catch (IOException) when (attempt < 10) { System.Threading.Thread.Sleep(2); }
                }
                if (File.Exists(path)) File.Replace(temp, path, null);
                else File.Move(temp, path);
            }
            finally { if (File.Exists(temp)) File.Delete(temp); }
        }

        /// <summary>Fast Play must have both local permission and an unexpired claim for the named agent.</summary>
        public static string Denial(string by)
        {
            try
            {
                JsonObject settings = Read(Settings);
                if (settings.ContainsKey("allowEditor") && !settings.GetBool("allowEditor"))
                    return "Editor Play Mode disabled. Use a standalone agent player.";
                JsonObject claim = Read(Path.Combine(Home, "editor-play.json"));
                if (string.IsNullOrEmpty(by) || claim.GetString("by") != by ||
                    Convert.ToInt64(claim.Get("until")) <= DateTimeOffset.UtcNow.ToUnixTimeSeconds())
                    return "Claim the idle editor first and pass the same name as 'by'.";
                return null;
            }
            catch (Exception e) { return "Cannot verify editor permission. " + e.Message; }
        }
    }

    /// <summary>Live view of the same local schedule, FIFO and limits used by the CLI. Never starts a polling process.</summary>
    internal sealed class AgentPlayPanel
    {
        private JsonObject _settings;
        private string _error, _saveError, _build, _players;
        private bool _dirty;
        private Vector2 _scroll;
        private double _refresh;

        public void Tick(EditorWindow window)
        {
            if (EditorApplication.timeSinceStartup < _refresh) return;
            _refresh = EditorApplication.timeSinceStartup + 1;
            try
            {
                if (!_dirty) Load();
                Refresh();
                _error = null;
            }
            catch (Exception e) { _error = e.Message; }
            window.Repaint();
        }

        private void Load()
        {
            var values = AgentPlayPolicy.Read(AgentPlayPolicy.Settings);
            var config = AgentPlayPolicy.Read(Path.Combine(AgenticToolsPackage.ProjectRoot, "tools", "agentplay", "agentplay.json"));
            void Default(string key, object value)
            {
                if (!values.ContainsKey(key)) values.Set(key, value);
            }
            Default("maxPlayers", config.Get("maxPlayers") ?? Math.Min(12, Math.Max(4, Environment.ProcessorCount / 2)));
            Default("playerWaitSeconds", 90);
            Default("batchSeconds", 300);
            Default("batching", true);
            Default("allowEditor", true);
            Default("preapprove", false);
            _settings = values;
        }

        private void Apply()
        {
            AgentPlayPolicy.Save(AgentPlayPolicy.Settings, _settings);
            _dirty = false;
            _saveError = null;
            _refresh = 0;
        }

        private static string Clock(object seconds) =>
            DateTimeOffset.FromUnixTimeSeconds((long)Convert.ToDouble(seconds)).LocalDateTime.ToString("HH:mm:ss");

        private static bool Alive(JsonObject row)
        {
            try
            {
                using var process = Process.GetProcessById(Convert.ToInt32(row.Get("pid")));
                return !process.HasExited && process.ProcessName.StartsWith("python", StringComparison.OrdinalIgnoreCase);
            }
            catch (ArgumentException) { return false; }
            catch (InvalidOperationException) { return false; }
        }

        private static IEnumerable<JsonObject> Rows(JsonObject data, string key) =>
            (data.GetList(key) ?? new List<object>()).OfType<JsonObject>();

        private void Refresh()
        {
            string home = AgentPlayPolicy.Home, room = AgentPlayPolicy.Room;
            var latest = AgentPlayPolicy.Read(Path.Combine(home, "latest.json"));
            var schedule = AgentPlayPolicy.Read(Path.Combine(home, "schedule.json"));
            var owner = schedule.GetObject("owner");
            var lines = new List<string>();
            if (owner != null && Alive(owner))
                lines.Add(owner.GetString("message") ?? $"{owner.GetString("phase")} by {owner.GetString("name")} since {Clock(owner.Get("since"))}");
            else lines.Add(owner != null ? "Builder exited" : schedule.GetString("last") ?? "Idle");
            lines.Add(latest.Count == 0 ? "No shared build yet" :
                $"Latest   {latest.GetString("builtAt")}   •   {latest.GetString("builtBy")}   •   {latest.Get("durationSeconds")}s\n{latest.GetString("name")}");
            foreach (var row in Rows(schedule, "queue").Where(Alive))
                lines.Add("Ready for shared build   " + row.GetString("name"));
            foreach (var plan in Rows(schedule, "plans"))
                if (Convert.ToDouble(plan.Get("eta")) > DateTimeOffset.UtcNow.ToUnixTimeSeconds())
                    lines.Add($"Expected at {Clock(plan.Get("eta"))}   {plan.GetString("name")}");
            _build = string.Join("\n", lines);

            lines.Clear();
            foreach (var process in Process.GetProcessesByName("AgentPlay"))
            {
                using (process)
                {
                    var game = AgentPlayPolicy.Read(Path.Combine(room, $"game-{process.Id}.json"));
                    lines.Add($"Running   {game.GetString("name") ?? "AgentPlay"}   •   PID {process.Id}");
                }
            }
            var queue = AgentPlayPolicy.Read(Path.Combine(room, "players.json"));
            int position = 0;
            double limit = Convert.ToDouble(AgentPlayPolicy.Read(AgentPlayPolicy.Settings).Get("playerWaitSeconds") ?? 90);
            foreach (var row in Rows(queue, "queue").Where(Alive))
            {
                double wait = Math.Min(limit, Convert.ToDouble(row.Get("wait") ?? limit));
                lines.Add($"#{++position}   {row.GetString("name")}   •   timeout {Clock(Convert.ToDouble(row.Get("at")) + wait)}");
            }
            if (position > 0) lines.Add(queue.GetString("reason") ?? "Waiting for a slot");
            _players = lines.Count == 0 ? "No players running or queued" : string.Join("\n", lines);
        }

        private void Number(string key, string label, int min = 0) =>
            _settings.Set(key, Math.Max(min, EditorGUILayout.IntField(label, Convert.ToInt32(_settings.Get(key)))));

        private void Toggle(string key, string label) =>
            _settings.Set(key, EditorGUILayout.ToggleLeft(label, _settings.GetBool(key)));

        public void Draw()
        {
            if (_error != null) EditorGUILayout.HelpBox(_error, MessageType.Error);
            if (_saveError != null) EditorGUILayout.HelpBox(_saveError, MessageType.Error);
            if (_settings == null) return;
            _scroll = EditorGUILayout.BeginScrollView(_scroll);
            EditorGUILayout.LabelField("Local test settings", EditorStyles.boldLabel);
            EditorGUI.BeginChangeCheck();
            Number("maxPlayers", "Standalone players", 1);
            Number("playerWaitSeconds", "Queue timeout (s)");
            Toggle("batching", "Wait for nearby agents before a full build");
            using (new EditorGUI.DisabledScope(!_settings.GetBool("batching")))
                Number("batchSeconds", "Maximum wait (s)");
            Toggle("allowEditor", "Allow agents to claim idle Editor Play Mode");
            Toggle("preapprove", "Preapprove routine silent tests");
            _dirty |= EditorGUI.EndChangeCheck();
            EditorGUILayout.HelpBox("Applies to waiting agents. Running players stay open. Full builds use no player slots. Sound still requires permission.", MessageType.None);
            using (new EditorGUI.DisabledScope(!_dirty))
            using (new EditorGUILayout.HorizontalScope())
            {
                if (GUILayout.Button("Apply settings"))
                {
                    try { Apply(); }
                    catch (Exception e) { _saveError = e.Message; }
                }
                if (GUILayout.Button("Revert edits")) { _dirty = false; _saveError = null; _refresh = 0; }
            }
            EditorGUILayout.Space();
            EditorGUILayout.LabelField("Shared build and plans", EditorStyles.boldLabel);
            EditorGUILayout.HelpBox(_build ?? "Reading build schedule…", MessageType.None);
            EditorGUILayout.LabelField("Players and queue", EditorStyles.boldLabel);
            EditorGUILayout.HelpBox(_players ?? "Reading player queue…", MessageType.None);
            EditorGUILayout.EndScrollView();
        }
    }
}
