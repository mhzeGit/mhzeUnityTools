using System;
using System.IO;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEngine;

namespace Gigaduck.AgenticTools
{
    /// <summary>
    /// An agent's Play Mode in the editor is silent: while the editor Play Mode claim is held (<c>agentplay.py editor
    /// claim</c>), in editors launched with <c>-agent</c> or <c>-runTests</c>, in batch mode, and when the
    /// <c>fast_play</c> MCP tool starts it. The editor's own
    /// "Mute Audio" switch is set (it covers AudioMixers and listener-bypassing sources) and put back afterwards. A person's
    /// own Play Mode is left alone. A check that needs the sound sets <c>EditorUtility.audioMasterMute = false</c> while it
    /// renders with <c>AudioRenderer</c>, which sends nothing to the speakers.
    /// </summary>
    [InitializeOnLoad]
    public static class AgentEditorSilence
    {
        /// <summary>SessionState flag: the next Play Mode is an agent's (set by the fast_play tool).</summary>
        public const string NextPlayKey = "AgentPlay.NextPlayIsAgents";

        private const string MutedKey = "AgentPlay.EditorMuted";
        private const string WasMutedKey = "AgentPlay.EditorWasMuted";

        static AgentEditorSilence()
        {
            EditorApplication.playModeStateChanged -= OnPlayMode;
            EditorApplication.playModeStateChanged += OnPlayMode;
        }

        private static void OnPlayMode(PlayModeStateChange state)
        {
            switch (state)
            {
                case PlayModeStateChange.ExitingEditMode:
                case PlayModeStateChange.EnteredPlayMode:
                    if (!SessionState.GetBool(MutedKey, false))
                    {
                        if (!AgentsPlay()) return;
                        SessionState.SetBool(WasMutedKey, EditorUtility.audioMasterMute);
                        SessionState.SetBool(MutedKey, true);
                    }

                    // Both moments: before the first frame, and again in case entering Play Mode set it back. Once only, so a
                    // check that unmutes for an offline render is not fought.
                    EditorUtility.audioMasterMute = true;
                    break;

                case PlayModeStateChange.EnteredEditMode:
                    SessionState.SetBool(NextPlayKey, false);
                    if (!SessionState.GetBool(MutedKey, false)) return;
                    SessionState.SetBool(MutedKey, false);
                    EditorUtility.audioMasterMute = SessionState.GetBool(WasMutedKey, false);
                    break;
            }
        }

        private static bool AgentsPlay()
        {
            string[] args = Environment.GetCommandLineArgs();
            return Application.isBatchMode
                || Array.IndexOf(args, "-agent") >= 0
                || Array.IndexOf(args, "-runTests") >= 0
                || SessionState.GetBool(NextPlayKey, false)
                || ClaimHeld();
        }

        /// <summary>Whether an agent holds the editor Play Mode claim (the file agentplay.py writes).</summary>
        private static bool ClaimHeld()
        {
            try
            {
                string claim = Path.Combine(Application.dataPath, "..", "Builds", "AgentPlay", "editor-play.json");
                if (!File.Exists(claim)) return false;
                Match until = Regex.Match(File.ReadAllText(claim), "\"until\"\\s*:\\s*(\\d+)");
                return until.Success && long.Parse(until.Groups[1].Value) > DateTimeOffset.UtcNow.ToUnixTimeSeconds();
            }
            catch (IOException)
            {
                return false;
            }
        }
    }
}
