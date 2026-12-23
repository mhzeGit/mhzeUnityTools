#if DEVELOPMENT_BUILD || UNITY_EDITOR || AGENT_PLAY
using System;
using System.Runtime.InteropServices;
using System.Threading;
using UnityEngine;

namespace Gigaduck.AgenticTools.AgentPlay
{
    /// <summary>
    /// The agent player's own mute in the Windows volume mixer, the lock that holds whatever the game does with its sound.
    /// A player started with <c>-agent</c> mutes itself before its first scene, on every output device, and keeps it so;
    /// with <c>-agent-audio</c> it unmutes instead (Windows remembers the mute of a program). The game itself is not touched,
    /// and recordings take their sound inside the game, before this mute.
    /// </summary>
    public static class AgentPlaySilence
    {
#if UNITY_STANDALONE_WIN && !UNITY_EDITOR
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.SubsystemRegistration)]
        private static void Boot()
        {
            string[] args = Environment.GetCommandLineArgs();
            if (Array.IndexOf(args, "-agent") < 0) return;
            bool mute = Array.IndexOf(args, "-agent-audio") < 0;
            if (SetWindowsMute(mute) < 0)
                Debug.LogWarning("Agent player: could not set its mute in the Windows volume mixer.");
            if (!mute) return;

            // Again all the time: an output device plugged in later, or a sound stream opened later, starts unmuted.
            new Thread(() =>
            {
                while (true)
                {
                    Thread.Sleep(200);
                    SetWindowsMute(true);
                }
            }) { IsBackground = true, Name = "AgentPlaySilence" }.Start();
        }
#endif

        /// <summary>Mutes or unmutes this process's sound on every active output device. The number of sessions set; -1 when Windows refused.</summary>
        public static int SetWindowsMute(bool muted)
        {
#if UNITY_STANDALONE_WIN || UNITY_EDITOR_WIN
            try
            {
                CoInitializeEx(IntPtr.Zero, 0); // this thread may already have COM: any answer is fine
                Guid clsid = new Guid("BCDE0395-E52F-467C-8E3D-C4579291692E");
                Guid iid = new Guid("A95664D2-9614-4F35-A746-DE8DB63617E6");
                if (CoCreateInstance(ref clsid, IntPtr.Zero, ClsctxAll, ref iid, out IntPtr enumerator) != 0) return -1;
                int set = 0;
                try
                {
                    if (Call<EnumEndpoints>(enumerator, 3)(enumerator, 0 /* render */, 1 /* active */, out IntPtr devices) != 0) return -1;
                    try
                    {
                        if (Call<GetCount>(devices, 3)(devices, out int count) != 0) return -1;
                        for (int i = 0; i < count; i++)
                        {
                            if (Call<GetItem>(devices, 4)(devices, i, out IntPtr device) != 0) continue;
                            try { set += MuteDevice(device, muted); }
                            finally { Marshal.Release(device); }
                        }
                    }
                    finally { Marshal.Release(devices); }
                }
                finally { Marshal.Release(enumerator); }

                return set;
            }
            catch (Exception)
            {
                return -1;
            }
#else
            return -1;
#endif
        }

#if UNITY_STANDALONE_WIN || UNITY_EDITOR_WIN
        private const int ClsctxAll = 23;

        private static int MuteDevice(IntPtr device, bool muted)
        {
            Guid managerId = new Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F");
            if (Call<Activate>(device, 3)(device, ref managerId, ClsctxAll, IntPtr.Zero, out IntPtr manager) != 0) return 0;
            int set = 0;
            try
            {
                // The process's default session, made here if need be: it is muted before the first sound reaches it.
                if (Call<GetSimpleVolume>(manager, 4)(manager, IntPtr.Zero, 0, out IntPtr own) == 0)
                    set += Mute(own, muted);

                // And any other session of this process (a video or a plugin may open its own).
                if (Call<GetPointer>(manager, 5)(manager, out IntPtr sessions) != 0) return set;
                try
                {
                    if (Call<GetCount>(sessions, 3)(sessions, out int count) != 0) return set;
                    uint me = GetCurrentProcessId();
                    Guid controlId = new Guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D");
                    Guid volumeId = new Guid("87CE5498-68D6-44E5-9215-6DA47EF883D8");
                    for (int i = 0; i < count; i++)
                    {
                        if (Call<GetItem>(sessions, 4)(sessions, i, out IntPtr session) != 0) continue;
                        try
                        {
                            if (Marshal.QueryInterface(session, ref controlId, out IntPtr control) != 0) continue;
                            try
                            {
                                if (Call<GetProcessId>(control, 14)(control, out uint pid) != 0 || pid != me) continue;
                                if (Marshal.QueryInterface(control, ref volumeId, out IntPtr volume) == 0)
                                    set += Mute(volume, muted);
                            }
                            finally { Marshal.Release(control); }
                        }
                        finally { Marshal.Release(session); }
                    }
                }
                finally { Marshal.Release(sessions); }
            }
            finally { Marshal.Release(manager); }

            return set;
        }

        private static int Mute(IntPtr volume, bool muted)
        {
            try { return Call<SetMute>(volume, 5)(volume, muted ? 1 : 0, IntPtr.Zero) == 0 ? 1 : 0; }
            finally { Marshal.Release(volume); }
        }

        /// <summary>Method number <paramref name="index"/> of a COM object's table (no COM interop, so Mono and IL2CPP agree).</summary>
        private static T Call<T>(IntPtr instance, int index) where T : Delegate
        {
            IntPtr table = Marshal.ReadIntPtr(instance);
            return Marshal.GetDelegateForFunctionPointer<T>(Marshal.ReadIntPtr(table, index * IntPtr.Size));
        }

        [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int EnumEndpoints(IntPtr self, int flow, int state, out IntPtr devices);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int GetCount(IntPtr self, out int count);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int GetItem(IntPtr self, int index, out IntPtr item);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int Activate(IntPtr self, ref Guid iid, int context, IntPtr parameters, out IntPtr instance);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int GetPointer(IntPtr self, out IntPtr value);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int GetSimpleVolume(IntPtr self, IntPtr sessionId, int flags, out IntPtr volume);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int GetProcessId(IntPtr self, out uint pid);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int SetMute(IntPtr self, int muted, IntPtr context);

        [DllImport("ole32.dll")] private static extern int CoInitializeEx(IntPtr reserved, int flags);
        [DllImport("ole32.dll")] private static extern int CoCreateInstance(ref Guid clsid, IntPtr outer, int context, ref Guid iid, out IntPtr instance);
        [DllImport("kernel32.dll")] private static extern uint GetCurrentProcessId();
#endif
    }
}
#endif
