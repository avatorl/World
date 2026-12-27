// The narrow strip shown when the window is collapsed. Click the date for the news and the weather for the chart; drag it to move it along the
// top edge of any monitor. It shows the date, the time, and the weather now and in 3, 6 and 9 hours.
using System.ComponentModel;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Threading;
using World.Core;

namespace World;

public partial class StripWindow : Window
{
    private bool _dragging;
    // The weather for all four moments. Fewer are shown while there is no room for all of them.
    private List<WeatherBlock> _weather = [];

    // Knows where the strips of the other apps are, so that this one doesn't cover them.
    public StripBand? Band { get; set; }

    // Fires once at the next full minute, and only while the strip is visible.
    private readonly DispatcherTimer _tick = new();
    private long _appearedAt;

    // Prepares the strip and gives it the glass look as soon as Windows has created it.
    public StripWindow()
    {
        InitializeComponent();
        SourceInitialized += (_, _) =>
        {
            var source = HwndSource.FromHwnd(new WindowInteropHelper(this).Handle)!;
            source.AddHook(Theme.KeepGlass);
            source.AddHook(FollowSize);
            Theme.ApplyGlass(this);
        };
        _tick.Tick += (_, _) => Refresh();
        IsVisibleChanged += (_, _) => { if (IsVisible) Refresh(); else _tick.Stop(); };
    }

    // The running app, which does the work behind the clicks.
    private static App App => (App)Application.Current;

    // Alt+F4 would close the strip for good, and a closed window can never be shown again. Exiting the app still works,
    // because closing can't be refused then.
    protected override void OnClosing(CancelEventArgs e) => e.Cancel = true;

    // Shows the current date and time, and arranges to do so again when the minute changes.
    public void Refresh()
    {
        _tick.Stop();
        var now = DateTime.Now;
        Date.Text = ClockText.Date(now);
        Time.Text = ClockText.Time(now);
        // The weather at the full hour closest to now, and 3, 6 and 9 hours later.
        var moments = new[] { 0, 3, 6, 9 }.Select(h => (Hours: h, Weather: App.Feed.Latest?.At(now.ToUniversalTime().AddHours(h))))
            .Where(m => m.Weather != null).ToList();
        _weather = moments.Select(m => WeatherBlock.Of(m.Hours == 0 ? "now" : $"+{m.Hours}h", m.Weather!)).ToList();
        ShowWeather();
        string[] lines = [ClockText.Full(now), .. moments.Select(m => WeatherBlock.Describe(m.Weather!)), .. App.Feed.Problem is { } problem ? new[] { problem } : []];
        SetTip(ClockPart, ClockText.Full(now) + "\nClick for the news");
        SetTip(WeatherPart, string.Join("\n", [.. lines.Skip(1), "Click for the chart"]));
        AutomationProperties.SetName(this, $"World. {ClockText.Time(now)}, {string.Join(". ", lines)}");
        if (!IsVisible) return;
        App.Feed.UpdateIfDue();
        _tick.Interval = ClockText.UntilNextMinute(now);
        _tick.Start();
    }

    // Changes a tooltip only if its text is new, so that an open one doesn't flicker.
    private static void SetTip(FrameworkElement part, string tip)
    {
        if (tip != part.ToolTip as string) part.ToolTip = tip;
    }

    // Shows as many of the weather blocks as fit between the other strips, the nearest moments first.
    private void ShowWeather()
    {
        int count = _weather.Count;
        if (IsVisible && Band != null && Settings.Current is { StripLeft: { } left, StripTop: { } top })
        {
            // The width without weather is what the strip has now minus the blocks it shows now.
            var scale = System.Windows.Media.VisualTreeHelper.GetDpi(this).DpiScaleX;
            double rest = ActualWidth - Blocks.ActualWidth, room = Band.RoomAt(left, top) / scale;
            double used = rest;
            count = _weather.TakeWhile(block => (used += block.WidthOf()) <= room).Count();
        }
        NoWeather.Visibility = _weather.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
        var fitting = _weather.Take(count).ToList();
        // Drawing again is only needed if something visible changed.
        if (Blocks.ItemsSource is not List<WeatherBlock> shown || !shown.SequenceEqual(fitting)) Blocks.ItemsSource = fitting;
    }

    // The strip can appear right under the mouse. After a double click on the window's title bar, the second click would
    // land on it and undo the first, so clicks are ignored for half a second.
    private bool JustAppeared => Environment.TickCount64 - _appearedAt < 500;

    // Appears where the user left it. The very first time, that is between the other strips, or the top centre of the monitor.
    public void ShowOnMonitorOf(Window main)
    {
        _appearedAt = Environment.TickCount64;
        Refresh();
        var monitor = StripBand.AreaOf(main);
        bool first = Settings.Current is not { StripLeft: not null, StripTop: not null };
        // Go to the right monitor before appearing, because its scaling decides how wide the strip becomes.
        if (first) Desktop.Move(this, monitor, keepSize: true);
        else StayInPlace();
        Show();
        // The first time, Windows reserves room for a title bar the strip does not have. Asking again gives the right size.
        SizeToContent = SizeToContent.Manual;
        SizeToContent = SizeToContent.WidthAndHeight;
        UpdateLayout();
        if (first)
        {
            // The very first time it goes between the other apps' strips, if there are any.
            int width = Desktop.PlaceOf(this).Width;
            var (left, top) = Band?.BetweenStrips(width) ?? (monitor.Left + (monitor.Width - width) / 2, monitor.Top);
            RememberPlace(left, top);
        }
        StayInPlace();
    }

    // Tells a click from a drag: a click leaves the strip where it was and opens the news or the weather.
    private void Pressed(object sender, MouseButtonEventArgs e)
    {
        if (JustAppeared) return;
        // What was clicked: everything but the date and time stands for the weather.
        var view = ClockPart.IsMouseOver ? View.News : View.Weather;
        var before = Desktop.PlaceOf(this);
        _dragging = true;
        try { DragMove(); } // returns when the mouse button is released
        // After a very quick click the button is already up again. That is simply a click.
        catch (InvalidOperationException) { }
        finally { _dragging = false; }
        var after = Desktop.PlaceOf(this);
        if (Math.Abs(after.Left - before.Left) < 4 && Math.Abs(after.Top - before.Top) < 4) App.ShowWindow(view);
        else
        {
            var monitor = StripBand.AreaOf(this);
            // Dropped close to the middle of the monitor, the strip snaps to it and stays there. Anywhere else it stays put.
            int near = 4 * StripBand.GapAt(after.Left, monitor.Top);
            Settings.Current.StripCentered = Math.Abs(after.Left - Placement.Middle(after.Width, monitor)) <= near;
            RememberPlace(Math.Max(monitor.Left, Math.Min(after.Left, monitor.Right - after.Width)), monitor.Top);
        }
        StayInPlace();
    }

    // Notes the strip's place in the settings, so it returns there after a restart.
    private static void RememberPlace(int left, int top) => (Settings.Current.StripLeft, Settings.Current.StripTop) = (left, top);

    // The strip grows and shrinks with its content. Windows sends this message once the strip really has its new size. WPF's
    // own "SizeChanged" comes too early: the old width would be used, and a growing strip would stick out of the screen.
    private IntPtr FollowSize(IntPtr window, int message, IntPtr wParam, IntPtr lParam, ref bool handled)
    {
        const int moved = 0x0003, resized = 0x0005;
        // Something else can move the strip too: Windows pushes windows out of the band while monitors disconnect and
        // return, for example after standby. Such a move is undone. The strip's own moves end here without a change.
        // Moved right after this message, because Windows is still busy with the window.
        if (message is moved or resized) Dispatcher.BeginInvoke(System.Windows.Threading.DispatcherPriority.Send, StayInPlace);
        return IntPtr.Zero;
    }

    // Puts the strip in the middle or where the user left it, against the top edge of that monitor. It moves aside only as far and as long
    // as needed: when it is too wide for that place, or while the monitor is disconnected.
    public void StayInPlace()
    {
        if (_dragging || Settings.Current is not { StripLeft: { } left, StripTop: { } top }) return;
        // Another strip may have become wider or narrower.
        ShowWeather();
        var now = Desktop.PlaceOf(this);
        var area = StripBand.AreaAt(left, top);
        // The saved place also says which monitor it is, so it is needed in the middle too.
        int wanted = Settings.Current.StripCentered ? Placement.Middle(now.Width, area) : left;
        var (x, y) = Placement.Strip(wanted, area.Top, now.Width, [area], StripBand.GapAt(left, top));
        // The saved place stays the goal, so the strip returns to it when the other one no longer needs the room.
        if (Band != null) x = Band.MakeRoom(x, y, IsVisible ? now.Width : 0, Settings.Current.StripCentered);
        if ((now.Left, now.Top) != (x, y)) Desktop.Move(this, new(x, y, x, y), keepSize: true);
    }
}
