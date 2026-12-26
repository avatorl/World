// Checks where the strip goes and what it says. The exit code is the number of failures.
using World.Core;

int failures = 0;
void Check(string what, object got, object expected)
{
    if (got.Equals(expected)) return;
    failures++;
    Console.WriteLine($"FAILED: {what}: got {got}, expected {expected}");
}

// The user's second screen, with ChromeMedia on the left and Claude Session Monitor on the right.
var screen = new Area(1920, 5, 3840, 1032);
(int Left, int Width)[] two = [(3234, 601), (1925, 576)];
Check("starts in the middle of the gap", Placement.MiddleOfWidestGap(251, two, screen, 5), (2501 + 3234 - 251) / 2);
Check("a free place is kept", Placement.Free(2700, 251, two, screen, 5), 2700);
Check("moves right of the left strip", Placement.Free(2400, 251, two, screen, 5), 2506);
Check("moves left of the right strip", Placement.Free(3200, 251, two, screen, 5), 3234 - 5 - 251);
Check("alone, it keeps its place", Placement.Free(2400, 251, [], screen, 5), 2400);
Check("stays on the screen", Placement.Free(3800, 251, [], screen, 5), 3840 - 5 - 251);
Check("no room: wanted place", Placement.Free(2000, 251, [(1925, 1910)], screen, 5), 2000);
Check("alone, starts in the middle", Placement.MiddleOfWidestGap(200, [], new(0, 0, 1000, 500), 5), 400);

var moment = new DateTime(2026, 12, 6, 9, 5, 59, 900);
Check("date", ClockText.Date(moment), "Dec 6");
Check("time", ClockText.Time(moment), "09:05");
Check("next minute", ClockText.UntilNextMinute(moment), TimeSpan.FromMilliseconds(120));

// A made-up forecast of three hours, with one missing.
var noon = new DateTime(2026, 12, 26, 12, 0, 0, DateTimeKind.Utc);
var forecast = new Forecast([new(noon, 5, 10, 10, Sky.Clear), new(noon.AddHours(1), 4, 80, 100, Sky.Rain), new(noon.AddHours(3), -3, 90, 100, Sky.Snow)]);
Check("at noon", forecast.At(noon)!.Sky, Sky.Clear);
Check("nearest hour", forecast.At(noon.AddMinutes(40))!.Temperature, 4.0);
Check("missing hour", forecast.At(noon.AddHours(2)) is null, true);
Check("after the end", forecast.At(noon.AddHours(20)) is null, true);
Check("before the start", forecast.At(noon.AddHours(-2)) is null, true);
Check("sun at noon", Forecast.SunIsUp(noon, 50, 20), true);
Check("sun in a winter evening", Forecast.SunIsUp(noon.AddHours(5), 50, 20), false);
Check("sun on the other side of the world", Forecast.SunIsUp(noon, -40, 175), false);
Check("middle of the screen", Placement.Middle(602, screen), 2579);
Check("in the middle and free", Placement.Free(2579, 602, two, screen, 5), 2579);
Check("pushed aside from the middle", Placement.Free(2579, 602, [(3150, 685), (1925, 576)], screen, 5), 3150 - 5 - 602);
Check("centered and free", Placement.Centered(602, two, screen, 5), 2579);
Check("middle taken: equal space on both sides", Placement.Centered(378, [(3001, 834), (1925, 579)], screen, 5), (2504 + 3001 - 378) / 2);
Check("middle taken, nothing on the left", Placement.Centered(602, [(3001, 834)], screen, 5), (1920 + 3001 - 602) / 2);
Check("widest gap", Placement.WidestGap(two, screen), (2501, 3234));

// The nightly refresh at three o'clock.
DateTime morning = new(2026, 12, 26, 6, 0, 0), night = new(2026, 12, 26, 3, 0, 5), beforeNight = new(2026, 12, 26, 1, 0, 0);
Check("never refreshed", Nightly.Wait(null, morning), TimeSpan.Zero);
Check("done this night", Nightly.Wait(night, morning), TimeSpan.FromHours(21));
Check("missed this night", Nightly.Wait(night.AddDays(-1), morning), TimeSpan.Zero);
Check("waits for tonight", Nightly.Wait(night.AddDays(-1), beforeNight), TimeSpan.FromHours(2));
Check("made up for in the evening, then tonight", Nightly.Wait(night.AddHours(-6), beforeNight), TimeSpan.FromHours(2));

// Checks of a weather source of your own, if you add any.
MoreChecks(Check);

Console.WriteLine(failures == 0 ? "All tests passed." : $"{failures} failed.");
return failures;

partial class Program { static partial void MoreChecks(Action<string, object, object> check); }
