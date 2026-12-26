// The words on the strip: month, day and time. Kept apart from the windows so that it can be tested.
using System.Globalization;

namespace World.Core;

public static class ClockText
{
    // The app's texts are English, whatever language Windows uses.
    private static readonly CultureInfo English = CultureInfo.GetCultureInfo("en-US");

    public static string Date(DateTime now) => now.ToString("MMM d", English);
    public static string Time(DateTime now) => now.ToString("HH:mm", English);
    // Shown when pointing at the strip, with the day of the week and the year.
    public static string Full(DateTime now) => now.ToString("dddd, d MMMM yyyy", English);

    // How long until the shown minute changes. A few milliseconds are added so the timer never fires just before it.
    public static TimeSpan UntilNextMinute(DateTime now) =>
        TimeSpan.FromMilliseconds(60_000 - (now.Second * 1000 + now.Millisecond) + 20);
}
