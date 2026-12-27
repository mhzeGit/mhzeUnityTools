#if DEVELOPMENT_BUILD || UNITY_EDITOR || AGENT_PLAY
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using Unity.Jobs.LowLevel.Unsafe;
using UnityEngine;
using UnityEngine.Rendering;

namespace Gigaduck.AgenticTools.AgentPlay
{
    /// <summary>
    /// How much picture an agent player draws. <c>light</c>: the cheapest picture an agent can still read (3D at a lower
    /// resolution under a sharp interface, smaller textures, no shadows, a frame rate cap). <c>normal</c>: the game as it is.
    /// <c>full</c>: the game as it is in a large window. Chosen at start (<c>-agent-quality</c>), switched with op
    /// <c>quality</c>; op <c>sharp</c> takes one full-quality picture with the interface and goes back.
    /// Everything is changed in the running process only: the quality level, which Unity stores for every copy of the game
    /// on the PC, is never switched by a preset, and no option is saved. Never active in the editor, whose render pipeline
    /// assets are files. The render pipeline is reached by name, so this package needs no pipeline reference.
    /// </summary>
    public static class AgentPlayQuality
    {
        public const string Light = "light", Normal = "normal", Full = "full";

        /// <summary>The preset in force.</summary>
        public static string Current { get; private set; } = Normal;

        /// <summary>A project's own part of the light mode: called when it comes into force; returns what undoes it.</summary>
        public static Func<Action> ProjectLight;

        private const float Crawl = 0.002f; // the clock while a sharp picture is made: a few milliseconds of game time in all
        private static readonly List<Action> Undo = new List<Action>();
        private static readonly Dictionary<string, string> Numbers = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
        {
            ["scale"] = "0.75",   // 3D picture, of each side of the window (half cost the same and showed less); the interface stays at the window's own size
            ["mip"] = "2",        // texture levels left away, as the game's own lowest level does (textures at a quarter of each side)
            ["shadows"] = "0",
            ["ssao"] = "0",       // screen space ambient occlusion
            ["msaa"] = "1",
            ["aniso"] = "0",
            ["workers"] = "4",    // worker threads of the engine (they wait by spinning, one per core by default)
        };

        private static string _folder, _levelName;
        private static int _fps = 30, _appliedLevel = -1;
        private static Vector2Int _lightRes = new Vector2Int(640, 360), _fullRes = new Vector2Int(1920, 1080);

        private static bool Allowed => !Application.isEditor;

        /// <summary>One line for <c>status</c> and <c>list</c>.</summary>
        public static string Describe()
        {
            string cap = Application.targetFrameRate > 0 && QualitySettings.vSyncCount == 0 ? Application.targetFrameRate + " fps cap" : "no fps cap";
            string three = Current == Light ? ", 3D " + Mathf.RoundToInt(Number("scale", 1f) * 100f) + " %" : "";
            return Current + " (" + Screen.width + "x" + Screen.height + three + ", " + cap + ")";
        }

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
        private static void Boot()
        {
            if (!Allowed) return;
            string[] args = Environment.GetCommandLineArgs();
            if (Arg(args, "-agent") == null) return;
            _folder = Arg(args, "-agent-out");
            _levelName = Arg(args, "-agent-level");
            foreach (string pair in (Arg(args, "-agent-light") ?? "").Split(';'))
            {
                int at = pair.IndexOf('=');
                if (at > 0) Numbers[pair.Substring(0, at).Trim()] = pair.Substring(at + 1).Trim();
            }

            if (int.TryParse(Arg(args, "-agent-fps"), out int fps) && fps > 0) _fps = fps;
            SetLevel();
            if (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null) { Current = "none"; Write(); return; }
            string preset = (Arg(args, "-agent-quality") ?? Normal).ToLowerInvariant();
            if (preset == Light)
            {
                if (TryRes(Arg(args, "-screen-width") + "x" + Arg(args, "-screen-height"), out Vector2Int res)) _lightRes = res;
                Apply(Light);
            }
            else Current = preset == Full ? Full : Normal;

            var go = new GameObject("AgentPlayQuality") { hideFlags = HideFlags.HideInHierarchy };
            UnityEngine.Object.DontDestroyOnLoad(go);
            go.AddComponent<Keeper>();
            Write();
        }

        /// <summary>The level a project names for its agent players (what a new player of the game gets), when another test left a different one.</summary>
        private static void SetLevel()
        {
            if (string.IsNullOrEmpty(_levelName)) return;
            int level = Array.IndexOf(QualitySettings.names, _levelName);
            if (level >= 0 && level != QualitySettings.GetQualityLevel()) QualitySettings.SetQualityLevel(level, true);
        }

        /// <summary>Puts a preset in force for the running player. Only the rendering changes; the game does not hear of it.</summary>
        public static string Apply(string preset)
        {
            if (!Allowed) return "quality presets change asset files in the editor: agent players only";
            if (preset != Light && preset != Normal && preset != Full) return "quality is light, normal or full (got '" + preset + "')";
            Restore();
            Current = preset;
            _appliedLevel = QualitySettings.GetQualityLevel();
            if (preset == Light) Lighten();
            Write();
            return null;
        }

        private static void Restore()
        {
            for (int i = Undo.Count - 1; i >= 0; i--)
            {
                try { Undo[i](); }
                catch (Exception e) { Debug.LogWarning("AgentPlayQuality restore: " + e.Message); }
            }

            Undo.Clear();
        }

        private static void Lighten()
        {
            // The frame cap: the largest single saving, an uncapped game draws as fast as the card can.
            Cap();
            int workers = (int)Number("workers", 0f);
            if (workers > 0 && workers < JobsUtility.JobWorkerCount)
            {
                JobsUtility.JobWorkerCount = workers;
                Undo.Add(JobsUtility.ResetJobWorkerCount);
            }

            Set(() => QualitySettings.globalTextureMipmapLimit, v => QualitySettings.globalTextureMipmapLimit = v,
                Mathf.Max(QualitySettings.globalTextureMipmapLimit, (int)Number("mip", 0f)), true);
            if (Number("aniso", 1f) <= 0f)
                Set(() => QualitySettings.anisotropicFiltering, v => QualitySettings.anisotropicFiltering = v, AnisotropicFiltering.Disable, true);

            // "pipeline": another level's render pipeline instead (its name), without switching the level.
            if (Numbers.TryGetValue("pipeline", out string other) && Array.IndexOf(QualitySettings.names, other) >= 0)
                Set(() => QualitySettings.renderPipeline, v => QualitySettings.renderPipeline = v, QualitySettings.GetRenderPipelineAssetAt(Array.IndexOf(QualitySettings.names, other)), true);

            RenderPipelineAsset asset = QualitySettings.renderPipeline != null ? QualitySettings.renderPipeline : GraphicsSettings.defaultRenderPipeline;
            if (asset != null)
            {
                Property(asset, "renderScale", Mathf.Clamp(Number("scale", 1f), 0.1f, 1f));
                Property(asset, "msaaSampleCount", Mathf.Max(1, (int)Number("msaa", 1f)));
                if (Number("shadows", 1f) <= 0f) Property(asset, "shadowDistance", 0f);
                if (Numbers.ContainsKey("hdr")) Property(asset, "supportsHDR", Number("hdr", 1f) > 0f);
                if (Numbers.ContainsKey("lights")) Property(asset, "maxAdditionalLightsCount", (int)Number("lights", 4f));
                if (Numbers.ContainsKey("lut")) Property(asset, "colorGradingLutSize", (int)Number("lut", 32f));
                if (Number("ssao", 1f) <= 0f) SwitchOffFeatures(asset, "ScreenSpaceAmbientOcclusion");
            }
            else if (QualitySettings.shadows != ShadowQuality.Disable && Number("shadows", 1f) <= 0f)
                Set(() => QualitySettings.shadows, v => QualitySettings.shadows = v, ShadowQuality.Disable, true);

            Action project = ProjectLight?.Invoke();
            if (project != null) Undo.Add(project);
        }

        private static void Cap()
        {
            int fps = _fps > 0 ? _fps : 30;
            Set(() => QualitySettings.vSyncCount, v => QualitySettings.vSyncCount = v, 0, true);
            Set(() => Application.targetFrameRate, v => Application.targetFrameRate = v, fps, false);
        }

        // Sets a value and remembers the old one. A value that belongs to the quality level goes back only while that level
        // is still the current one (the game may have switched it).
        private static void Set<T>(Func<T> get, Action<T> set, T value, bool ofLevel)
        {
            T old = get();
            if (EqualityComparer<T>.Default.Equals(old, value)) return;
            int level = QualitySettings.GetQualityLevel();
            set(value);
            Undo.Add(() => { if (!ofLevel || QualitySettings.GetQualityLevel() == level) set(old); });
        }

        private static void Property(object target, string name, object value)
        {
            PropertyInfo p = target.GetType().GetProperty(name, BindingFlags.Public | BindingFlags.Instance);
            if (p == null || !p.CanWrite) return;
            object old = p.GetValue(target);
            if (Equals(old, value)) return;
            p.SetValue(target, value);
            Undo.Add(() => p.SetValue(target, old));
        }

        private static void SwitchOffFeatures(RenderPipelineAsset asset, string typeName)
        {
            FieldInfo list = asset.GetType().GetField("m_RendererDataList", BindingFlags.NonPublic | BindingFlags.Instance);
            if (!(list?.GetValue(asset) is Array renderers)) return;
            foreach (object data in renderers)
            {
                if (data == null || !(data.GetType().GetProperty("rendererFeatures")?.GetValue(data) is IList features)) continue;
                MethodInfo dirty = data.GetType().GetMethod("SetDirty", BindingFlags.Public | BindingFlags.Instance, null, Type.EmptyTypes, null);
                foreach (object feature in features)
                {
                    if (feature == null || feature.GetType().Name != typeName) continue;
                    Type t = feature.GetType();
                    MethodInfo setActive = t.GetMethod("SetActive");
                    if (setActive == null || !(t.GetProperty("isActive")?.GetValue(feature) is bool on) || !on) continue;
                    setActive.Invoke(feature, new object[] { false });
                    dirty?.Invoke(data, null);
                    object f = feature, d = data;
                    Undo.Add(() => { setActive.Invoke(f, new object[] { true }); dirty?.Invoke(d, null); });
                }
            }
        }

        private static float Number(string key, float fallback) =>
            Numbers.TryGetValue(key, out string s) && float.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out float v) ? v : fallback;

        private static bool TryRes(string text, out Vector2Int res)
        {
            res = default;
            string[] parts = (text ?? "").ToLowerInvariant().Split('x');
            if (parts.Length != 2 || !int.TryParse(parts[0], out int w) || !int.TryParse(parts[1], out int h) || w < 64 || h < 64 || w > 7680 || h > 4320) return false;
            res = new Vector2Int(w, h);
            return true;
        }

        private static string Arg(string[] args, string key)
        {
            for (int i = 0; i < args.Length; i++)
                if (string.Equals(args[i], key, StringComparison.OrdinalIgnoreCase))
                    return i + 1 < args.Length && !args[i + 1].StartsWith("-") ? args[i + 1] : "";
            return null;
        }

        private static void Write()
        {
            if (string.IsNullOrEmpty(_folder)) return;
            try { File.WriteAllText(Path.Combine(_folder, "quality.txt"), Describe()); }
            catch (IOException) { }
        }

        // ------------------------------------------------------------------ ops

        /// <summary>quality {set: light|normal|full, fps?, res?}: switches (no <c>set</c>: only answers what is in force).</summary>
        internal static IEnumerator Op(Dictionary<string, object> c, Dictionary<string, object> r, Action<string> fail)
        {
            string preset = AgentPlayOps.S(c, "set", null);
            if (preset != null)
            {
                preset = preset.ToLowerInvariant();
                int fps = AgentPlayOps.I(c, "fps", 0);
                if (fps > 0) _fps = fps;
                string error = Apply(preset);
                if (error != null) { fail(error); yield break; }
                if (preset != Light)
                {
                    Application.targetFrameRate = fps > 0 ? fps : -1;
                    if (fps > 0) QualitySettings.vSyncCount = 0;
                }

                Vector2Int res = preset == Full ? _fullRes : _lightRes;
                string wanted = AgentPlayOps.S(c, "res", null);
                if (wanted != null && !TryRes(wanted, out res)) { fail("res is WIDTHxHEIGHT"); yield break; }
                if (SystemInfo.graphicsDeviceType != GraphicsDeviceType.Null && (Screen.width != res.x || Screen.height != res.y))
                {
                    Screen.SetResolution(res.x, res.y, FullScreenMode.Windowed);
                    for (int i = 0; i < 4; i++) yield return null;
                }

                Write();
            }

            r["quality"] = Current;
            r["picture"] = Describe();
        }

        /// <summary>
        /// sharp {res: "1920x1080", name?, pos?, look_at?|euler?, fov?, ui: true, arms?, hide: [..]}: one picture of the finished
        /// screen in full quality, at any size, from the player's eye or a free camera. The game stands still for it (its clock
        /// stops but for the one crawling frame that is drawn, the sound is paused, then as before); the window, the view and
        /// the input are not touched.
        /// <c>now: true</c> takes the screen exactly as it is, in the quality in force, at the window's size (what a light
        /// player sees), and the game runs on.
        /// </summary>
        internal static IEnumerator Sharp(Dictionary<string, object> c, Dictionary<string, object> r, Action<string> fail)
        {
            if (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null) { fail("this player has no GPU (-nographics): start it without --headless to take pictures"); yield break; }
            if (AgentPlayOps.B(c, "now", false)) { yield return Screenshot(c, r); yield break; }
            if (ContentStudio.Active != null) { fail("a studio take is running: it has its own pictures (studio still)"); yield break; }
            Vector2Int size = _fullRes;
            string wanted = AgentPlayOps.S(c, "res", null);
            if (wanted != null && !TryRes(wanted, out size)) { fail("res is WIDTHxHEIGHT, at most 7680x4320"); yield break; }
            if (c.ContainsKey("w") || c.ContainsKey("h"))
                size = new Vector2Int(Mathf.Clamp(AgentPlayOps.I(c, "w", size.x), 64, 7680), Mathf.Clamp(AgentPlayOps.I(c, "h", size.y), 64, 4320));

            var clock = System.Diagnostics.Stopwatch.StartNew();
            float scale = Time.timeScale, game = Time.time;
            // A game that was paused stays paused for the picture too.
            float crawl = scale > 0f ? Mathf.Min(scale, Crawl) : 0f;
            bool soundPaused = AudioListener.pause;
            string was = Current;
            string path = PicturePath(c, "sharp_");
            StudioRig rig = null;
            var parts = new Dictionary<string, object>();
            try
            {
                // Stopped: what runs on real time but waits for a stopped game (dialog) waits.
                Time.timeScale = 0f;
                AudioListener.pause = true;
                AgentPlayRecorder.Held = true;
                try
                {
                    if (was == Light) Apply(Full);
                    // The rebuilt renderer and the full textures are ready after a few frames of the usual speed.
                    for (int i = 0, smooth = 0; i < 40 && smooth < 3; i++)
                    {
                        yield return null;
                        smooth = Time.unscaledDeltaTime < 0.1f ? smooth + 1 : 0;
                    }

                    // One crawling frame for the picture: a game takes a stopped clock for its pause menu and hides things.
                    Time.timeScale = crawl;
                    yield return null;
                    yield return new WaitForEndOfFrame();
                    parts["full"] = (int)clock.ElapsedMilliseconds;

                    rig = new StudioRig();
                    var camera = new Dictionary<string, object> { ["mode"] = c.ContainsKey("pos") ? "pose" : "player" };
                    if (c.TryGetValue("pos", out object pos)) camera["pos"] = pos;
                    if (c.TryGetValue("look_at", out object look)) camera["lookAt"] = look;
                    if (c.TryGetValue("euler", out object euler)) camera["euler"] = euler;
                    if (c.TryGetValue("fov", out object fov)) camera["fov"] = fov;
                    var setup = new Dictionary<string, object> { ["camera"] = camera };
                    if (c.TryGetValue("hide", out object hide)) setup["hide"] = hide;
                    string error = rig.Setup(setup, size.x, size.y);
                    if (error != null) { fail(error); yield break; }
                    List<Renderer> arms = c.ContainsKey("pos") && !AgentPlayOps.B(c, "arms", false) ? HideArms() : null;
                    try
                    {
                        rig.Advance(0f, 0f);
                        ContentStudio.SaveSharpPng(rig, size.x, size.y, path, AgentPlayOps.B(c, "ui", true));
                        parts["picture"] = (int)clock.ElapsedMilliseconds;
                    }
                    finally
                    {
                        if (arms != null) foreach (Renderer a in arms) if (a != null) a.forceRenderingOff = false;
                    }
                }
                finally
                {
                    Time.timeScale = 0f;
                    rig?.Dispose();
                    Canvas.ForceUpdateCanvases();
                    if (was == Light && Current != Light) Apply(Light);
                }

                // Still frozen until frames come at their usual speed again (the light textures and renderer are being put back).
                for (int i = 0, smooth = 0; i < 40 && smooth < 3; i++)
                {
                    yield return null;
                    smooth = Time.unscaledDeltaTime < 0.1f ? smooth + 1 : 0;
                }

                parts["back"] = (int)clock.ElapsedMilliseconds;
                // The first frames with the clock running again count as ordinary ones, however long they really take.
                bool ownStep = Time.captureDeltaTime == 0f && scale > 0f;
                if (ownStep) Time.captureDeltaTime = 1f / 30f;
                try
                {
                    if (Time.timeScale == 0f) Time.timeScale = scale;
                    yield return null;
                    yield return null;
                }
                finally { if (ownStep) Time.captureDeltaTime = 0f; }
            }
            finally
            {
                if (Time.timeScale == 0f || Time.timeScale == crawl) Time.timeScale = scale;
                AudioListener.pause = soundPaused;
                AgentPlayRecorder.Held = false;
            }

            r["ms"] = parts;
            r["file"] = "shots/" + Path.GetFileName(path);
            r["path"] = path;
            r["size"] = size.x + "x" + size.y;
            r["tookMs"] = (int)clock.ElapsedMilliseconds;
            r["gameSeconds"] = Math.Round(Time.time - game, 3); // what the game's clock moved: two ordinary frames
            r["quality"] = Current;
        }

        private static string PicturePath(Dictionary<string, object> c, string prefix)
        {
            string name = AgentPlayOps.S(c, "name", prefix + DateTime.Now.ToString("HHmmss_fff", CultureInfo.InvariantCulture));
            foreach (char bad in Path.GetInvalidFileNameChars()) name = name.Replace(bad, '_');
            return Path.Combine(AgentPlayOps.OutputFolder ?? ".", "shots", name + ".png");
        }

        private static IEnumerator Screenshot(Dictionary<string, object> c, Dictionary<string, object> r)
        {
            yield return new WaitForEndOfFrame();
            Texture2D screen = ScreenCapture.CaptureScreenshotAsTexture();
            string path = PicturePath(c, "screen_");
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            File.WriteAllBytes(path, screen.EncodeToPNG());
            r["file"] = "shots/" + Path.GetFileName(path);
            r["path"] = path;
            r["size"] = screen.width + "x" + screen.height;
            r["quality"] = Current;
            UnityEngine.Object.Destroy(screen);
        }

        /// <summary>The first-person arms and what they hold hang under the eye: a free camera leaves them out.</summary>
        private static List<Renderer> HideArms()
        {
            var hidden = new List<Renderer>();
            Camera eye = AgentPlayOps.ViewCamera != null ? AgentPlayOps.ViewCamera() : null;
            if (eye == null) eye = Camera.main;
            if (eye == null) return hidden;
            foreach (Renderer x in eye.GetComponentsInChildren<Renderer>(false))
            {
                if (x.forceRenderingOff) continue;
                x.forceRenderingOff = true;
                hidden.Add(x);
            }

            return hidden;
        }

        // Keeps the light preset over what the game itself sets: a switched quality level, and the frame cap its options
        // screen puts back. A test that drives the clock itself (captureDeltaTime) keeps its own pacing.
        private sealed class Keeper : MonoBehaviour
        {
            private void Start() => Write();

            private void LateUpdate()
            {
                if (Current != Light) return;
                if (QualitySettings.GetQualityLevel() != _appliedLevel) Apply(Light);
                else if (Time.captureDeltaTime == 0f && (Application.targetFrameRate != _fps || QualitySettings.vSyncCount != 0))
                {
                    QualitySettings.vSyncCount = 0;
                    Application.targetFrameRate = _fps;
                }
            }
        }
    }
}
#endif
