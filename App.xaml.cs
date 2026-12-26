// Starts the app, switches between the window (weather or news) and the strip, and keeps the tray icon next to the clock.
using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;
using System.Windows.Threading;
using Microsoft.Win32;
using Drawing = System.Drawing;
using Forms = System.Windows.Forms;

// Load the Windows libraries that this app calls only from Windows' own folder. Otherwise Windows would look in the app's
// folder first, where a harmful file with the same name could be waiting, for example among downloads.
[assembly: DefaultDllImportSearchPaths(DllImportSearchPath.System32)]

namespace World;

public partial class App : Application
{
    // The signal by which a second start asks the running copy to show its window.
    private const string InstanceName = @"Local\World.Show";
    private EventWaitHandle? _showSignal;
    private Forms.NotifyIcon? _tray;
    private MainWindow? _window;
    private StripWindow? _strip;
    private StripBand? _band;
    // Two timers, each running only while there is something to wait for: saving changed settings and removing a message.
    private readonly DispatcherTimer _save = new() { Interval = TimeSpan.FromSeconds(0.7) };
    private readonly DispatcherTimer _messageOver = new() { Interval = TimeSpan.FromSeconds(8) };

    // The weather forecast shown on the strip.
    public WeatherFeed Feed { get; } = new();

    // The server behind the news pages, and the nightly refresh of all news sites.
    public NewsServer News { get; } = new();
    private NewsSchedule? _newsSchedule;

    // A message for the user, shown for a few seconds in whichever view is open.
    public string? Message { get; private set; }

    // Prepares everything when the app starts: settings, both views and the tray icon.
    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);

        // Only one copy runs at a time. A second start just asks the first one to show its window.
        bool first;
        try { _showSignal = new EventWaitHandle(false, EventResetMode.AutoReset, InstanceName, out first); }
        // Windows doesn't let a normal program signal one that runs as administrator.
        catch (UnauthorizedAccessException)
        {
            MessageBox.Show("World is already running as administrator. Exit it with its cloud icon next to the clock and start it again normally.", "World");
            Shutdown();
            return;
        }
        if (!first)
        {
            // Windows only lets the program the user just started come to the front; pass that right on.
            AllowSetForegroundWindow(-1 /* any program */);
            _showSignal.Set();
            Shutdown();
            return;
        }
        // A mistake in one click or key press must not end the app. Explain it and carry on.
        DispatcherUnhandledException += (_, problem) =>
        {
            problem.Handled = true;
            Say($"Something went wrong, but the app keeps running. If it happens again, exit and restart it. (Details: {problem.Exception.Message})");
        };
        // Show the window whenever a second start gives the signal (see above). -1 means: wait without a time limit.
        ThreadPool.RegisterWaitForSingleObject(_showSignal, (_, _) => Dispatcher.BeginInvoke(ShowWindow), null, -1, false);

        Settings.Load();
        Theme.Apply();
        _window = new MainWindow { Topmost = Settings.Current.AlwaysOnTop };
        _strip = new StripWindow();
        Settings.Current.PropertyChanged += SettingChanged;
        // The band follows the strip's place and height. It is there while either view is open, not only the strip:
        // otherwise all maximized windows would change size each time the strip is expanded or collapsed.
        _strip.Band = _band = new StripBand(_strip.StayInPlace);
        Settings.Current.PropertyChanged += (_, change) =>
        {
            if (change.PropertyName is nameof(Settings.KeepSpace) or nameof(Settings.FontSize) or nameof(Settings.StripLeft) or nameof(Settings.StripTop)) UpdateBand();
        };
        _window.IsVisibleChanged += (_, _) => UpdateBand();
        _strip.IsVisibleChanged += (_, _) => UpdateBand();
        _save.Tick += (_, _) => SaveSettings();
        _messageOver.Tick += (_, _) => { _messageOver.Stop(); Message = null; RefreshViews(); };
        // Follow Windows when the user switches it between dark and light mode, and when monitors change.
        SystemEvents.UserPreferenceChanged += WindowsLookChanged;
        SystemEvents.DisplaySettingsChanged += MonitorsChanged;
        // The strip must show the right time straight away after the clock was changed or the PC woke up.
        SystemEvents.TimeChanged += ClockChanged;
        SystemEvents.PowerModeChanged += PowerChanged;
        Feed.Changed += () => { if (_strip.IsVisible) _strip.Refresh(); };
        CreateTray();
        _window.SetIcon(_tray!.Icon!.Handle);
        // At sign-in a full window would be in the way, so then the app opens as the strip.
        if (e.Args.Contains(Autostart.Argument)) Collapse();
        else ShowWindow();
        if (Settings.Current.Problem is { } problem) Say(problem);
        _newsSchedule = new NewsSchedule(News);
        _newsSchedule.Plan();
        // The news server runs in the background, so the news opens at once. The weather and the strip come first.
        var prepare = new DispatcherTimer { Interval = TimeSpan.FromSeconds(3) };
        prepare.Tick += (_, _) => { prepare.Stop(); News.Prepare(); };
        prepare.Start();
    }

    // The clock was changed, or the PC woke up: show the current time.
    private void ClockChanged(object? sender, EventArgs e) => Dispatcher.BeginInvoke(() => { RefreshViews(); _newsSchedule?.Plan(); });
    private void PowerChanged(object sender, PowerModeChangedEventArgs e)
    {
        if (e.Mode != PowerModes.Resume) return;
        // The forecast may be hours old. The next minute's round gets a new one.
        Dispatcher.BeginInvoke(() => { Feed.CheckSoon(); RefreshViews(); _newsSchedule?.Plan(); });
    }

    // Draws the view that is open again, for example with a new message or other colours.
    private void RefreshViews()
    {
        if (_window!.IsVisible) _window.Refresh();
        if (_strip!.IsVisible) _strip.Refresh();
    }

    // Builds the tray icon and its right-click menu.
    private void CreateTray()
    {
        var menu = new Forms.ContextMenuStrip();
        menu.Items.Add("Show weather", null, (_, _) => ShowWindow(View.Weather));
        menu.Items.Add("Show news", null, (_, _) => ShowWindow(View.News));
        menu.Items.Add("Collapse to strip", null, (_, _) => Collapse());
        menu.Items.Add(new Forms.ToolStripSeparator());
        menu.Items.Add(new Forms.ToolStripMenuItem(AppInfo.VersionText) { Enabled = false });
        menu.Items.Add("Exit", null, (_, _) => Shutdown());
        _tray = new Forms.NotifyIcon { ContextMenuStrip = menu, Text = "World", Icon = DrawIcon(), Visible = true };
        _tray.MouseClick += (_, e) => { if (e.Button == Forms.MouseButtons.Left) ShowWindow(); };
    }

    // Shows the full window with what it showed last. Used by the tray icon and when the app is started again.
    private void ShowWindow() => ShowWindow(_window!.View);

    // Shows the weather or the news instead of the strip and gives the window the keyboard.
    public void ShowWindow(View view)
    {
        _strip!.Hide();
        _window!.ShowInPlace(view);
        _window.Refresh();
        _window.Activate();
    }

    // Shows the strip instead of the full window. Each returns to its own last place.
    public void Collapse()
    {
        if (_strip!.IsVisible) return;
        _strip.ShowOnMonitorOf(_window!);
        _window!.Conceal();
    }

    // Shows a message for a few seconds in the window.
    public void Say(string message)
    {
        Message = message;
        _messageOver.Stop();
        _messageOver.Start();
        RefreshViews();
    }

    // Opens a web page in the user's browser.
    public void OpenInBrowser(string page)
    {
        try { Process.Start(new ProcessStartInfo(page) { UseShellExecute = true })?.Dispose(); }
        catch (Win32Exception e) { Say($"Your browser could not be opened. The page is {page}. (Details: {e.Message})"); }
    }

    // Writes the settings file, and tells the user if that fails.
    private void SaveSettings()
    {
        _save.Stop();
        Settings.Current.Save();
        if (Settings.Current.Problem is { } problem) Say(problem);
    }

    // Applies a changed setting right away. Settings not listed here are looked up when they are needed.
    private void SettingChanged(object? sender, PropertyChangedEventArgs e)
    {
        // This one is not kept in the settings file, so there is nothing to save.
        if (e.PropertyName == nameof(Settings.StartWithWindows))
        {
            if (Autostart.Problem is { } problem) Say(problem);
            return;
        }
        // If the settings file could not be read, the user's own choices may still be in it. The app noting where its windows
        // are is no reason to replace it then; only a choice the user makes now is.
        if (Settings.Current.FileIsUnread
            && e.PropertyName is (nameof(Settings.StripLeft) or nameof(Settings.StripTop) or nameof(Settings.WindowPlace) or nameof(Settings.NewsPlace) or nameof(Settings.NewsRefreshed))) return;
        // Saved shortly after the last change, so dragging a slider does not write the file dozens of times.
        _save.Stop();
        _save.Start();
        switch (e.PropertyName)
        {
            case nameof(Settings.Theme) or nameof(Settings.FontSize) or nameof(Settings.Transparency):
                RefreshLook();
                break;
            case nameof(Settings.LightChart):
                _window!.ChartColoursChanged();
                break;
            case nameof(Settings.StripCentered):
                if (_strip!.IsVisible) _strip.StayInPlace();
                break;
            case nameof(Settings.AlwaysOnTop):
                _window!.Topmost = Settings.Current.AlwaysOnTop;
                break;
        }
    }

    // Gives both views the current colours, text size and glass.
    private void RefreshLook()
    {
        Theme.Apply();
        Theme.ApplyGlass(_window!);
        Theme.ApplyGlass(_strip!);
        RefreshViews();
    }

    // A monitor was connected, removed or resized, so the strip and its band may have to move.
    private void MonitorsChanged(object? sender, EventArgs e)
    {
        Dispatcher.BeginInvoke(_strip!.StayInPlace);
        UpdateBand();
    }

    // Reserves the band for the strip, or gives it back. It waits until the app has finished what it is doing, because one
    // view closes just before the other opens, and the band should not disappear in between.
    private void UpdateBand() => Dispatcher.BeginInvoke(DispatcherPriority.Background, () =>
    {
        bool wanted = Settings.Current.KeepSpace && (_window!.IsVisible || _strip!.IsVisible);
        _band!.Want(wanted && Settings.Current is { StripLeft: { } left, StripTop: { } top } ? (left, top) : null, Settings.Current.FontSize * 2);
    });

    // The user changed something about how Windows looks. It only matters here if the app follows Windows' dark or light mode.
    private void WindowsLookChanged(object sender, UserPreferenceChangedEventArgs e)
    {
        if (e.Category == UserPreferenceCategory.General && Settings.Current.Theme == ThemeChoice.Automatic)
            Dispatcher.BeginInvoke(RefreshLook);
    }

    // Draws the tray icon: a white cloud on a blue square, readable on a dark and a light taskbar.
    private static Drawing.Icon DrawIcon()
    {
        using var bitmap = new Drawing.Bitmap(32, 32);
        using (var g = Drawing.Graphics.FromImage(bitmap))
        {
            g.SmoothingMode = Drawing.Drawing2D.SmoothingMode.AntiAlias;
            using var back = new Drawing.SolidBrush(Drawing.Color.FromArgb(59, 130, 196));
            g.FillEllipse(back, 0, 0, 31, 31);
            // A cloud: three circles on a flat base.
            g.FillEllipse(Drawing.Brushes.White, 5, 14, 11, 11);
            g.FillEllipse(Drawing.Brushes.White, 10, 8, 14, 14);
            g.FillEllipse(Drawing.Brushes.White, 17, 14, 11, 11);
            g.FillRectangle(Drawing.Brushes.White, 11, 18, 12, 7);
        }
        // Copy the icon, then release the original: Windows does not free it by itself.
        IntPtr handle = bitmap.GetHicon();
        using var temporary = Drawing.Icon.FromHandle(handle);
        var icon = (Drawing.Icon)temporary.Clone();
        DestroyIcon(handle);
        return icon;
    }

    // Cleans up however the app ends: through "Exit" or because Windows shuts down.
    protected override void OnExit(ExitEventArgs e)
    {
        if (_save.IsEnabled) Settings.Current.Save();
        SystemEvents.UserPreferenceChanged -= WindowsLookChanged;
        SystemEvents.DisplaySettingsChanged -= MonitorsChanged;
        SystemEvents.TimeChanged -= ClockChanged;
        SystemEvents.PowerModeChanged -= PowerChanged;
        // Without this the icon would stay next to the clock until the mouse passes over it.
        _tray?.Dispose();
        // Give the space at the top of the screen back.
        _band?.Dispose();
        base.OnExit(e);
    }

    // Declarations of the Windows functions used above.
    [DllImport("user32.dll")] private static extern bool AllowSetForegroundWindow(int pid);
    [DllImport("user32.dll")] private static extern bool DestroyIcon(IntPtr icon);
}
