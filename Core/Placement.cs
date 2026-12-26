// Decides where a window may go, in screen pixels. Only calculations, so they can be checked without real monitors.
namespace World.Core;

// A rectangle on the desktop. All monitors share one coordinate system, so positions can be negative.
public readonly record struct Area(int Left, int Top, int Right, int Bottom)
{
    public int Width => Right - Left;
    public int Height => Bottom - Top;
}

public static class Placement
{
    // How much of a window's title bar must be on a monitor for the user to be able to grab it.
    private const int TitleHeight = 30, GrabWidth = 100, GrabHeight = 20;

    // Returns the wanted place unchanged if the window can be reached there. Otherwise, for example when its monitor
    // was disconnected, returns the nearest place where the whole window is visible.
    // "monitors" holds the part of each monitor that is not taken by the taskbar.
    public static Area Fit(Area wanted, IReadOnlyList<Area> monitors)
    {
        foreach (var m in monitors)
            if (Overlap(wanted.Left, wanted.Right, m.Left, m.Right) >= GrabWidth
                && Overlap(wanted.Top, wanted.Top + TitleHeight, m.Top, m.Bottom) >= GrabHeight)
                return wanted;
        if (monitors.Count == 0) return wanted;

        var near = Nearest(wanted.Left + wanted.Width / 2, wanted.Top + wanted.Height / 2, monitors);
        int width = Math.Min(wanted.Width, near.Width), height = Math.Min(wanted.Height, near.Height);
        int left = Math.Clamp(wanted.Left, near.Left, near.Right - width), top = Math.Clamp(wanted.Top, near.Top, near.Bottom - height);
        return new(left, top, left + width, top + height);
    }

    // Returns where the strip goes: at the top edge of the monitor that holds the wanted point, or of the nearest one,
    // moved sideways only as far as needed to be completely visible, with "gap" pixels between it and the edges.
    public static (int Left, int Top) Strip(int left, int top, int width, IReadOnlyList<Area> monitors, int gap)
    {
        if (monitors.Count == 0) return (left, top);
        var m = Nearest(left, top, monitors);
        return (Math.Max(m.Left + gap, Math.Min(left, m.Right - gap - width)), m.Top);
    }

    // Puts two strips on one monitor next to each other, "gap" pixels apart. "first" is the one that wants to be further
    // left. If they would overlap, the second moves to the right; if there is no room, the first moves to the left. Both apps
    // calculate this from the same numbers, so they always agree. Only if both together are wider than the monitor do they
    // still overlap.
    public static (int First, int Second) SideBySide((int Left, int Width) first, (int Left, int Width) second, Area monitor, int gap)
    {
        int right = Math.Max(second.Left, first.Left + first.Width + gap);
        right = Math.Min(right, monitor.Right - gap - second.Width);
        int left = Math.Min(first.Left, right - gap - first.Width);
        return (Math.Max(monitor.Left + gap, left), right);
    }

    // Returns the left edge closest to the wanted one at which a strip of this width covers none of the other strips and
    // stays on the monitor. If there is no room anywhere, the wanted place (kept on the monitor) is returned.
    public static int Free(int left, int width, IReadOnlyList<(int Left, int Width)> others, Area monitor, int gap)
    {
        int lowest = monitor.Left + gap, highest = Math.Max(lowest, monitor.Right - gap - width);
        int wanted = Math.Clamp(left, lowest, highest);
        // The best place is the wanted one, or directly beside one of the other strips.
        var places = others.SelectMany(o => new[] { o.Left - gap - width, o.Left + o.Width + gap }).Append(wanted)
            .Where(x => x >= lowest && x <= highest && others.All(o => x + width + gap <= o.Left || x >= o.Left + o.Width + gap))
            .ToList();
        return places.Count == 0 ? wanted : places.MinBy(x => Math.Abs(x - wanted));
    }

    // Returns the left edge that puts a strip exactly in the middle of the monitor.
    public static int Middle(int width, Area monitor) => monitor.Left + (monitor.Width - width) / 2;

    // Returns the left edge for a strip that belongs in the middle: exactly there if no other strip is in the way, and
    // otherwise in the middle of the widest free stretch, so that the space on both sides is equal.
    public static int Centered(int width, IReadOnlyList<(int Left, int Width)> others, Area monitor, int gap)
    {
        int middle = Middle(width, monitor);
        return Free(middle, width, others, monitor, gap) == middle ? middle : MiddleOfWidestGap(width, others, monitor, gap);
    }

    // Returns the left edge that puts a strip in the middle of the widest free stretch.
    public static int MiddleOfWidestGap(int width, IReadOnlyList<(int Left, int Width)> others, Area monitor, int gap)
    {
        var (from, to) = WidestGap(others, monitor);
        return Free((from + to - width) / 2, width, others, monitor, gap);
    }

    // Returns the widest stretch of the monitor that no other strip uses.
    public static (int From, int To) WidestGap(IReadOnlyList<(int Left, int Width)> others, Area monitor)
    {
        int from = monitor.Left, bestFrom = monitor.Left, bestTo = monitor.Left;
        foreach (var o in others.OrderBy(o => o.Left).Append((Left: monitor.Right, Width: 0)))
        {
            if (o.Left - from > bestTo - bestFrom) (bestFrom, bestTo) = (from, o.Left);
            from = Math.Max(from, o.Left + o.Width);
        }
        return (bestFrom, bestTo);
    }

    // Returns the monitor closest to a point.
    private static Area Nearest(int x, int y, IReadOnlyList<Area> monitors) => monitors.MinBy(m =>
    {
        // The distance is zero in the direction in which the point is already within the monitor.
        long dx = Math.Max(0, Math.Max(m.Left - x, x - (m.Right - 1))), dy = Math.Max(0, Math.Max(m.Top - y, y - (m.Bottom - 1)));
        return dx * dx + dy * dy;
    });

    // How many pixels two stretches have in common; negative if there is a gap between them.
    private static int Overlap(int from1, int to1, int from2, int to2) => Math.Min(to1, to2) - Math.Max(from1, from2);
}
