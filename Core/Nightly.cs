// Works out when the daily night-time job has to run.
namespace World.Core;

public static class Nightly
{
    // Three o'clock at night.
    public static readonly TimeSpan At = TimeSpan.FromHours(3);

    // How long to wait from now until the next run. If the last run was before the most recent night (the PC was off or
    // asleep), it is made up for at once. All times are local.
    public static TimeSpan Wait(DateTime? last, DateTime now)
    {
        var tonight = now.Date + At;
        var latest = now >= tonight ? tonight : tonight.AddDays(-1);
        return last is { } done && done >= latest ? latest.AddDays(1) - now : TimeSpan.Zero;
    }
}
