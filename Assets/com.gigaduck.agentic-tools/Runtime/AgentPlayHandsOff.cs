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
    /// <c>-agent</c> ignores every real mouse, keyboard and gamepad and never holds the mouse pointer. Its window is an ordinary
    /// one all the same: a click brings it to the front, its title bar moves it. The game is not told about any of that.
    /// The virtual devices agents drive (<see cref="AgentPlayInput"/>) work as before.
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
            Application.quitting += LetGoOfWindow;
            // A thread, not Update: a scene load blocks the main thread for seconds, and Unity may make a new window.
            new Thread(() =>
            {
                while (!_quitting)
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

        /// <summary>For the player's status: whether the game gets clicks and keys from its window, and whether that is in front.</summary>
        public static string WindowState
        {
            get
            {
#if UNITY_STANDALONE_WIN && !UNITY_EDITOR
                IntPtr window = OwnWindow();
                if (window == IntPtr.Zero) return "no window";
                return (window == _window ? "ignores input" : "takes input") + (GetForegroundWindow() == window ? ", in front" : "");
#else
                return "not checked";
#endif
            }
        }

#if UNITY_STANDALONE_WIN && !UNITY_EDITOR
        private delegate IntPtr WindowProc(IntPtr window, uint message, IntPtr w, IntPtr l);

        private const int StartMs = 10000, PersonMs = 1000, HitCaption = 2, HitLeft = 10, HitBottomRight = 17;
        private static readonly WindowProc Filter = OnMessage; // kept here, or the collector takes it while Windows still calls it
        private static readonly uint ForgetFocus = RegisterWindowMessage("AgentPlayHandsOff.ForgetFocus");
        private static readonly IntPtr Bottom = new IntPtr(1);
        private static IntPtr _window, _unityProc, _lastOther;
        private static volatile bool _quitting, _dragging;
        private static bool _wasInFront;
        private static int _since, _clickedAt, _personAt;

        private static void GuardWindow()
        {
            IntPtr window = OwnWindow();
            if (window == IntPtr.Zero) return;
            int now = Environment.TickCount;
            if (window != _window && !_quitting)
            {
                _unityProc = GetWindowLongPtr(window, -4);
                _since = now;
                _clickedAt = _personAt = now - StartMs;
                SetWindowLongPtr(window, -4, Marshal.GetFunctionPointerForDelegate(Filter));
                _window = window;
                PostMessage(window, ForgetFocus, IntPtr.Zero, IntPtr.Zero);
            }

            if (_dragging) Drag(window);

            // Mouse buttons, Tab, Alt and the Windows keys: how a person changes windows without clicking this one.
            if (Down(1) || Down(2) || Down(0x09) || Down(0x12) || Down(0x5B) || Down(0x5C)) _personAt = now;

            IntPtr front = GetForegroundWindow();
            if (front != window)
            {
                _wasInFront = false;
                if (front != IntPtr.Zero) _lastOther = front;
                return;
            }

            ClipCursor(IntPtr.Zero); // only while it is in front, so another program's own lock is never touched
            if (_wasInFront) return;

            // A person may bring it to the front. A player that comes there by itself, as it starts, gives the focus back.
            bool person = now - _clickedAt < PersonMs || (now - _since > StartMs && now - _personAt < PersonMs);
            if (person) _wasInFront = true;
            else SetForegroundWindow(_lastOther != IntPtr.Zero && IsWindow(_lastOther) ? _lastOther : GetShellWindow());
        }

        /// <summary>
        /// Stands between Windows and Unity's own window code. Unity never hears of a key, a click or the focus, so the game
        /// cannot react to them, lock the pointer or hide it; Windows itself does what a window does.
        /// </summary>
        [AOT.MonoPInvokeCallback(typeof(WindowProc))]
        private static IntPtr OnMessage(IntPtr window, uint message, IntPtr w, IntPtr l)
        {
            if (message == ForgetFocus)
            {
                CallWindowProc(_unityProc, window, 0x0006, IntPtr.Zero, IntPtr.Zero); // WM_ACTIVATE: inactive
                return CallWindowProc(_unityProc, window, 0x0008, IntPtr.Zero, IntPtr.Zero); // WM_KILLFOCUS
            }

            if (message >= 0x0100 && message <= 0x0109) return IntPtr.Zero; // keys and characters
            if (message >= 0x0200 && message <= 0x020E) return IntPtr.Zero; // the mouse over the picture
            switch (message)
            {
                case 0x0010: // WM_CLOSE. Unity would end the scripting runtime inside this very call and hang.
                    Application.Quit();
                    return IntPtr.Zero;
                case 0x0021: // WM_MOUSEACTIVATE
                    _clickedAt = Environment.TickCount;
                    return DefWindowProc(window, message, w, l);
                case 0x0006: // WM_ACTIVATE
                case 0x0007: // WM_SETFOCUS
                case 0x0008: // WM_KILLFOCUS
                case 0x001C: // WM_ACTIVATEAPP
                case 0x0020: // WM_SETCURSOR: the ordinary arrow
                case 0x0086: // WM_NCACTIVATE
                case 0x00FF: // WM_INPUT
                case 0x0240: // WM_TOUCH
                    return DefWindowProc(window, message, w, l);
                case 0x00A1: // WM_NCLBUTTONDOWN
                    int hit = (int)w.ToInt64();
                    if (hit >= HitLeft && hit <= HitBottomRight) return IntPtr.Zero; // the agent chose the size of the picture
                    if (hit != HitCaption) break;
                    _dragging = true; // Windows' own dragging would stop the game for as long as the button is held
                    return IntPtr.Zero;
                case 0x00A3: // WM_NCLBUTTONDBLCLK: no maximizing
                    return IntPtr.Zero;
                case 0x0112: // WM_SYSCOMMAND
                    switch (w.ToInt64() & 0xFFF0)
                    {
                        case 0xF020: // minimize: behind everything, because a minimized game draws no picture
                            SetWindowPos(window, Bottom, 0, 0, 0, 0, 0x0013);
                            if (_lastOther != IntPtr.Zero && IsWindow(_lastOther)) SetForegroundWindow(_lastOther);
                            return IntPtr.Zero;
                        case 0xF000: // size
                        case 0xF010: // move by keys
                        case 0xF030: // maximize
                        case 0xF100: // menu by keys
                            return IntPtr.Zero;
                    }
                    break;
            }

            if (message >= 0x0245 && message <= 0x0257) return DefWindowProc(window, message, w, l); // pen and touch pointers
            return CallWindowProc(_unityProc, window, message, w, l);
        }

        private static void Drag(IntPtr window)
        {
            int button = GetSystemMetrics(23) != 0 ? 2 : 1; // left and right may be swapped
            if (GetCursorPos(out Point from) && GetWindowRect(window, out Rect start))
            {
                while (!_quitting && Down(button) && GetCursorPos(out Point at))
                {
                    SetWindowPos(window, IntPtr.Zero, start.left + at.x - from.x, start.top + at.y - from.y, 0, 0, 0x4015);
                    Thread.Sleep(8);
                }
            }

            _dragging = false;
        }

        private static bool Down(int key) => (GetAsyncKeyState(key) & 0x8000) != 0;

        /// <summary>Before the scripting runtime ends: Windows must not call into it any more.</summary>
        private static void LetGoOfWindow()
        {
            _quitting = true;
            if (_window != IntPtr.Zero && IsWindow(_window)) SetWindowLongPtr(_window, -4, _unityProc);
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
        [DllImport("user32.dll", EntryPoint = "GetWindowLongPtrW")] private static extern IntPtr GetWindowLongPtr(IntPtr window, int index);
        [DllImport("user32.dll", EntryPoint = "SetWindowLongPtrW")] private static extern IntPtr SetWindowLongPtr(IntPtr window, int index, IntPtr value);
        [DllImport("user32.dll", EntryPoint = "CallWindowProcW")] private static extern IntPtr CallWindowProc(IntPtr proc, IntPtr window, uint message, IntPtr w, IntPtr l);
        [DllImport("user32.dll", EntryPoint = "DefWindowProcW")] private static extern IntPtr DefWindowProc(IntPtr window, uint message, IntPtr w, IntPtr l);
        [DllImport("user32.dll", EntryPoint = "PostMessageW")] private static extern bool PostMessage(IntPtr window, uint message, IntPtr w, IntPtr l);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern uint RegisterWindowMessage(string name);
        [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int width, int height, uint flags);
        [DllImport("user32.dll")] private static extern bool GetWindowRect(IntPtr window, out Rect rect);
        [DllImport("user32.dll")] private static extern bool GetCursorPos(out Point point);
        [DllImport("user32.dll")] private static extern short GetAsyncKeyState(int key);
        [DllImport("user32.dll")] private static extern int GetSystemMetrics(int index);
        [DllImport("user32.dll")] private static extern bool IsWindow(IntPtr window);
        [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] private static extern bool SetForegroundWindow(IntPtr window);
        [DllImport("user32.dll")] private static extern IntPtr GetShellWindow();
        [DllImport("user32.dll")] private static extern bool ClipCursor(IntPtr area);
        [DllImport("kernel32.dll")] private static extern uint GetCurrentProcessId();

        [StructLayout(LayoutKind.Sequential)] private struct Point { public int x, y; }
        [StructLayout(LayoutKind.Sequential)] private struct Rect { public int left, top, right, bottom; }
#endif
    }
}
#endif
