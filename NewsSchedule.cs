// Collects and sorts the news of all sites once a day, at three o'clock at night. If the PC is off or asleep then, it is
// done a few minutes after World starts or the PC wakes up. A single timer waits for the next time; nothing runs in between.
using System.Windows.Threading;
using World.Core;

namespace World;

public sealed class NewsSchedule
{
    // Gives Windows and the network time to get ready after a start, and avoids asking all the time after a failure.
    private static readonly TimeSpan Settle = TimeSpan.FromMinutes(2), Retry = TimeSpan.FromHours(1);
    private readonly DispatcherTimer _timer = new();
    private readonly NewsServer _server;
    private bool _busy;

    public NewsSchedule(NewsServer server)
    {
        _server = server;
        _timer.Tick += async (_, _) => await Run();
    }

    // Sets the timer for the next run. Also call this after the clock was changed or the PC woke up.
    public void Plan()
    {
        if (!_busy) Start(Nightly.Wait(Settings.Current.NewsRefreshed, DateTime.Now) + Settle);
    }

    private void Start(TimeSpan wait) { _timer.Stop(); _timer.Interval = wait; _timer.Start(); }

    // Refreshes all sites. This uses the AI key, which costs a few cents at most.
    private async Task Run()
    {
        _timer.Stop();
        if (_busy) return;
        _busy = true;
        var started = DateTime.Now;
        bool done = await _server.RefreshAllAsync();
        _busy = false;
        if (!done) { Start(Retry); return; }
        Settings.Current.NewsRefreshed = started;
        Plan();
    }
}
