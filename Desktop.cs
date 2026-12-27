// Asks Windows where windows and monitors are, and moves windows. Everything is in real screen pixels, because WPF's own
// units are unreliable when the monitors use different scaling.
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;
using World.Core;
using Forms = System.Windows.Forms;

namespace World;

// How long all processor cores together have been switched on, and how much of that they had nothing to do.
public readonly record struct ProcessorTimes(long Total, long Idle)
{
    // How busy the processor was since an earlier moment, in percent.
    public int LoadSince(ProcessorTimes earlier) =>
        Total > earlier.Total ? (int)Math.Round(100 - 100.0 * (Idle - earlier.Idle) / (Total - earlier.Total)) : 0;
}

public static class Desktop
{
    // The usable part of every monitor, without the taskbar.
    public static List<Area> Monitors() => Forms.Screen.AllScreens.Select(s => ToArea(s.WorkingArea)).ToList();

    // Where the window is now.
    public static Area PlaceOf(Window window)
    {
        GetWindowRect(HandleOf(window), out var place);
        return place;
    }

    // Where a maximized or minimized window goes back to, and whether it is, or will again be, maximized.
    public static (Area Place, bool Maximized) NormalPlaceOf(Window window)
    {
        var answer = new WindowPlacement { Size = Marshal.SizeOf<WindowPlacement>() };
        GetWindowPlacement(HandleOf(window), ref answer);
        const int showsMaximized = 3, restoresToMaximized = 2;
        return (answer.Normal, answer.State == showsMaximized || (answer.Flags & restoresToMaximized) != 0);
    }

    // Moves a window, and also gives it this size unless keepSize is set. Doesn't activate it or bring it to the front.
    public static void Move(Window window, Area place, bool keepSize = false)
    {
        const uint noSize = 0x0001, noReorder = 0x0004, noActivate = 0x0010;
        uint how = noReorder | noActivate | (keepSize ? noSize : 0);
        IntPtr handle = HandleOf(window);
        SetWindowPos(handle, IntPtr.Zero, place.Left, place.Top, place.Width, place.Height, how);
        // When a window arrives on a monitor with other scaling, WPF resizes it. The second time it is already there and
        // gets exactly the size asked for.
        if (!keepSize && PlaceOf(window) != place) SetWindowPos(handle, IntPtr.Zero, place.Left, place.Top, place.Width, place.Height, how);
    }

    // How much of the PC's memory is free, in percent. If Windows doesn't say, all of it counts as free.
    public static int FreeMemory()
    {
        var answer = new MemoryStatus { Size = Marshal.SizeOf<MemoryStatus>() };
        return GlobalMemoryStatusEx(ref answer) ? (int)(100 * answer.Free / answer.Total) : 100;
    }

    // The processor's working time until now. If Windows doesn't say, it counts as idle.
    public static ProcessorTimes ProcessorTimes() =>
        // Windows counts the idle time as part of the system's time.
        GetSystemTimes(out long idle, out long system, out long programs) ? new(system + programs, idle) : default;

    // Windows' own number for the window. It is created first if the window has never been shown.
    private static IntPtr HandleOf(Window window) => new WindowInteropHelper(window).EnsureHandle();

    // Translates a rectangle from Windows Forms into the app's own kind.
    private static Area ToArea(System.Drawing.Rectangle r) => new(r.Left, r.Top, r.Right, r.Bottom);

    // Declarations of the Windows functions used above.
    [StructLayout(LayoutKind.Sequential)]
    private struct WindowPlacement
    {
        public int Size, Flags, State, MinimizedX, MinimizedY, MaximizedX, MaximizedY;
        public Area Normal;
    }
    [StructLayout(LayoutKind.Sequential)]
    private struct MemoryStatus
    {
        public int Size, UsedPercent;
        public ulong Total, Free, PageTotal, PageFree, VirtualTotal, VirtualFree, Extended;
    }
    [DllImport("kernel32.dll")] private static extern bool GetSystemTimes(out long idle, out long system, out long programs);
    [DllImport("kernel32.dll")] private static extern bool GlobalMemoryStatusEx(ref MemoryStatus status);
    [DllImport("user32.dll")] private static extern bool GetWindowRect(IntPtr window, out Area rect);
    [DllImport("user32.dll")] private static extern bool GetWindowPlacement(IntPtr window, ref WindowPlacement placement);
    [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int width, int height, uint flags);
}
