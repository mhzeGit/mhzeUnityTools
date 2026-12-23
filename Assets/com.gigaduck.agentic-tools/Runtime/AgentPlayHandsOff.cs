#if DEVELOPMENT_BUILD || UNITY_EDITOR || AGENT_PLAY
using System;
using System.Runtime.InteropServices;
using System.Threading;
using UnityEngine;
#if AGENTIC_INPUT_SYSTEM
using UnityEngine.InputSystem;
#endif

namespace Gigaduck.AgenticTools.AgentPlay
{
    /// <summary>
    /// Keeps the person at this PC out of an agent's player, and the player out of their way. A player started with
    /// <c>-agent</c> ignores every real mouse, keyboard and gamepad, takes no click, and never keeps the focus or holds the
    /// mouse pointer. The virtual devices agents drive (<see cref="AgentPlayInput"/>) work as before.
    /// <c>-agent-user-input</c> turns this off, for a person who wants to play the agent's build. Never active in the editor.
    /// </summary>
    public static class AgentPlayHandsOff
    {
        /// <summary>True while real input is shut out.</summary>
        public static bool Active { get; private set; }

        /// <summary>How many times a real device was switched off (once per device, again when one is plugged in).</summary>
        public static int SwitchedOff { get; private set; }

#if !UNITY_EDITOR
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.SubsystemRegistration)]
        private static void Boot()
        {
            string[] args = Environment.GetCommandLineArgs();
            if (Array.IndexOf(args, "-agent") < 0 || Array.IndexOf(args, "-agent-user-input") >= 0) return;
            Active = true;
#if AGENTIC_INPUT_SYSTEM
            InputSystem.onBeforeUpdate += SwitchOffRealDevices;
#endif
#if UNITY_STANDALONE_WIN
            // A thread, not Update: a scene load blocks the main thread for seconds, and Unity enables its window again
            // when it changes the resolution.
            new Thread(() =>
            {
                while (true)
                {
                    try { GuardWindow(); }
                    catch (Exception) { /* the window is closing */ }
                    Thread.Sleep(50);
                }
            }) { IsBackground = true, Name = "AgentPlayHandsOff" }.Start();
#endif
        }
#endif

#if AGENTIC_INPUT_SYSTEM
        /// <summary>
        /// Real devices are the ones Windows reports (native); devices added from code are the agents' own. Before every
        /// update, so a gamepad plugged in later, or a device switched on again, never gets an event through. (Marking events
        /// as handled is not enough: since Input System 1.20.0 that only silences actions, <c>Mouse.current</c> still changes.)
        /// </summary>
        private static void SwitchOffRealDevices()
        {
            var devices = InputSystem.devices;
            for (int i = 0; i < devices.Count; i++)
            {
                InputDevice device = devices[i];
                if (!device.native || !device.enabled) continue;
                InputSystem.DisableDevice(device);
                SwitchedOff++;
            }
        }
#endif

        /// <summary>For the player's status: whether its window takes clicks and keys, and whether it has the focus.</summary>
        public static string WindowState
        {
            get
            {
#if UNITY_STANDALONE_WIN && !UNITY_EDITOR
                IntPtr window = OwnWindow();
                if (window == IntPtr.Zero) return "no window";
                return (IsWindowEnabled(window) ? "takes input" : "ignores input") + (GetForegroundWindow() == window ? ", has the focus" : "");
#else
                return "not checked";
#endif
            }
        }

#if UNITY_STANDALONE_WIN && !UNITY_EDITOR
        private static IntPtr _lastOther;

        private static void GuardWindow()
        {
            IntPtr window = OwnWindow();
            if (window == IntPtr.Zero) return;

            // A disabled window gets no mouse button, movement or key from Windows, and a click does not activate it.
            if (IsWindowEnabled(window)) EnableWindow(window, false);

            IntPtr front = GetForegroundWindow();
            if (front != window)
            {
                if (front != IntPtr.Zero) _lastOther = front;
                return;
            }

            // Brought to the front through the taskbar or Alt+Tab: give the focus back, and let go of the pointer the game
            // may have locked. Only while it is in front, so another program's own lock is never touched.
            ClipCursor(IntPtr.Zero);
            SetForegroundWindow(_lastOther != IntPtr.Zero && IsWindow(_lastOther) ? _lastOther : GetShellWindow());
        }

        private static IntPtr OwnWindow()
        {
            uint me = GetCurrentProcessId();
            IntPtr window = IntPtr.Zero;
            while ((window = FindWindowEx(IntPtr.Zero, window, "UnityWndClass", null)) != IntPtr.Zero)
            {
                GetWindowThreadProcessId(window, out uint owner);
                if (owner == me) return window;
            }

            return IntPtr.Zero;
        }

        [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern IntPtr FindWindowEx(IntPtr parent, IntPtr after, string type, string title);
        [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr window, out uint process);
        [DllImport("user32.dll")] private static extern bool EnableWindow(IntPtr window, bool enable);
        [DllImport("user32.dll")] private static extern bool IsWindowEnabled(IntPtr window);
        [DllImport("user32.dll")] private static extern bool IsWindow(IntPtr window);
        [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] private static extern bool SetForegroundWindow(IntPtr window);
        [DllImport("user32.dll")] private static extern IntPtr GetShellWindow();
        [DllImport("user32.dll")] private static extern bool ClipCursor(IntPtr area);
        [DllImport("kernel32.dll")] private static extern uint GetCurrentProcessId();
#endif
    }
}
#endif
