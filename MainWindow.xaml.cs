// The window with the weather chart or the news. Both are web pages in Microsoft's Edge browser control: the chart from
// the connected weather source and the news from the feed's own server on this PC. The browser runs only while the window is open;
// the weather stays loaded after that, so that it can be opened again at once, as long as the PC has enough free memory.
// The window also holds the settings.
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Threading;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;
using World.Core;

namespace World;

// What the window shows.
public enum View { Weather, News }

public partial class MainWindow : Window
{
    // A made-up web address that stands for the app's own "page" folder, so no web server is needed.
    private const string LocalHost = "world.localpage";
    // Where the app itself put the window. While it is still there, the user has not moved it.
    private Area? _putAt;
    // The server behind the news pages, and the page that is open now.
    private static NewsServer _news => App.News;
    private string _newsPage = "/start";
    // What the window shows now, or showed last while it is hidden.
    public View View { get; private set; } = View.Weather;
    // The browser showing the page; there is none while the window is hidden.
    private WebView2? _browser;
    // Whether that page has been loaded without a problem.
    private bool _loaded;
    // The browser with the weather after the window was closed. It ends if the PC has less free memory than this, or if its
    // processor is busier than this. Both in percent.
    private const int LeastFreeMemory = 25, MostProcessorLoad = 75;
    private WebView2? _kept;
    // Every five minutes both are read four times, 15 seconds apart. The middle of the four values counts, so that a short
    // peak doesn't end the browser.
    private static readonly TimeSpan BetweenReadings = TimeSpan.FromSeconds(15), BeforeReadings = TimeSpan.FromMinutes(5) - 4 * BetweenReadings;
    private readonly DispatcherTimer _checkPc = new();
    private readonly List<int> _freeMemory = [], _processorLoad = [];
    // How long the processor had been working when it was last looked at; empty before the first reading.
    private ProcessorTimes? _processorBefore;
    // The forecast that was the newest when the weather page was loaded. If there is another one now, the page is outdated.
    private Forecast? _pageForecast;
    // The window outside the screens in which the page is refreshed; there is one only during that time.
    private Window? _backstage;

    // Prepares the window: the settings panel and the reactions to messages from Windows.
    public MainWindow()
    {
        InitializeComponent();
        SettingsPanel.DataContext = Settings.Current;
        _news.WindowOpen = () => IsVisible && View == View.News;
        VersionText.Text = AppInfo.VersionText;
        // Press the choice button that matches the saved setting.
        foreach (RadioButton b in ThemeChoices.Children) b.IsChecked = (string)b.Tag == Settings.Current.Theme.ToString();
        _checkPc.Tick += (_, _) => CheckPc();
        App.Feed.Changed += RefreshKept;
        SourceInitialized += (_, _) =>
        {
            var source = HwndSource.FromHwnd(new WindowInteropHelper(this).Handle)!;
            source.AddHook(Theme.KeepGlass);
            source.AddHook(CollapseOnTitleClick);
            source.AddHook(MaximizeInsideTaskbar);
            source.AddHook(KeepShape);
            source.AddHook(RememberAfterMove);
            Theme.ApplyGlass(this);
        };
        IsVisibleChanged += (_, _) =>
        {
            if (IsVisible) { OpenPage(); return; }
            if (View == View.Weather && _loaded) KeepPage();
            else ClosePage();
            // The news always opens with the first site.
            _newsPage = "/start";
            _news.RestartIfDue();
        };
    }

    // The running app, which does the work behind the clicks.
    private static App App => (App)Application.Current;

    private string LoadingText => View == View.News ? "Opening the news…" : "Loading the weather chart…";

    // Starts the browser and loads the chart or the news. The window is already visible while this happens.
    private async void OpenPage()
    {
        if (_browser != null) return;
        bool news = View == View.News;
        if (!news && TakeKept()) return;
        string? chart = WeatherSource.Current?.ChartPage;
        // Without a chart to show, the window only says why.
        if (!news && chart == null)
        {
            Status.Text = WeatherSource.Current == null ? WeatherSource.Missing : $"{WeatherSource.Current.Name} has no chart to show.";
            return;
        }
        var browser = _browser = new WebView2();
        Browser.Children.Add(browser);
        _loaded = false;
        Status.Text = LoadingText;
        try
        {
            // The browser keeps its own data (such as the answer to a cookie prompt) in the app's folder, apart from Edge.
            var environment = await CoreWebView2Environment.CreateAsync(null, Path.Combine(Settings.Folder, "browser"));
            await browser.EnsureCoreWebView2Async(environment);
            // The window may have been closed, or opened anew, while the browser was starting.
            if (browser != _browser) return;
            var core = browser.CoreWebView2;
            SetPageColours(browser);
            string pages = Path.Combine(AppContext.BaseDirectory, "page");
            if (Directory.Exists(pages)) core.SetVirtualHostNameToFolderMapping(LocalHost, pages, CoreWebView2HostResourceAccessKind.Deny);
            // Links that want a new window open in the user's own browser. Only ordinary web addresses are passed on.
            core.NewWindowRequested += (_, e) =>
            {
                e.Handled = true;
                if (Uri.TryCreate(e.Uri, UriKind.Absolute, out var address) && address.Scheme == Uri.UriSchemeHttps) App.OpenInBrowser(address.AbsoluteUri);
            };
            core.NavigationCompleted += (_, e) =>
            {
                if (browser != _browser) return;
                _loaded = e.IsSuccess;
                Status.Text = e.IsSuccess ? "" : news ? "The news page could not be loaded. Press F5 or the reload button."
                    : "The chart could not be loaded. Check the internet connection and press F5 or the reload button.";
            };
            // The browser takes the keyboard, so Esc and F5 are passed on from here.
            browser.PreviewKeyDown += KeyPressed;
            if (news)
            {
                string server = await _news.StartAsync();
                if (browser != _browser) return;
                // The window shows only the feed's own pages. Anything else opens in the user's own browser.
                core.NavigationStarting += (_, e) =>
                {
                    if (e.Uri.StartsWith(server + "/", StringComparison.Ordinal)) return;
                    e.Cancel = true;
                    if (Uri.TryCreate(e.Uri, UriKind.Absolute, out var address) && address.Scheme == Uri.UriSchemeHttps) App.OpenInBrowser(address.AbsoluteUri);
                };
                // If the page has to be opened anew with F5, it is the same one.
                core.SourceChanged += (_, _) => { if (core.Source.StartsWith(server + "/", StringComparison.Ordinal)) _newsPage = core.Source[server.Length..]; };
                // The page reports Esc when it has nothing of its own to close.
                core.WebMessageReceived += (_, e) => { if (e.WebMessageAsJson == "\"collapse\"") Dispatcher.BeginInvoke(App.Collapse); };
                core.Navigate(server + _newsPage);
            }
            else
            {
                // A file of the app's own, or a page on the internet.
                string address = chart!.StartsWith("https://", StringComparison.OrdinalIgnoreCase) ? chart : $"https://{LocalHost}/{chart}";
                _pageForecast = App.Feed.Latest;
                core.Navigate(address + ChosenPage);
            }
        }
        // The news server explains by itself what is wrong.
        catch (NewsProblem e)
        {
            if (browser != _browser) return;
            ClosePage();
            Status.Text = e.Message;
        }
        // Whatever goes wrong while starting the browser, the app itself keeps running.
        catch (Exception e)
        {
            if (browser != _browser) return;
            ClosePage();
            Status.Text = "This page could not be shown. Install or repair \"Microsoft Edge WebView2 Runtime\" and open this window again. " +
                          $"(Details: {e.Message})";
        }
    }

    // Tells the web page to use dark or light colours, like the app. The chart can stay light if the user prefers that.
    private void SetPageColours(WebView2 browser)
    {
        bool news = View == View.News, dark = Theme.IsDark && (news || !Settings.Current.LightChart);
        browser.CoreWebView2.Profile.PreferredColorScheme = dark ? CoreWebView2PreferredColorScheme.Dark : CoreWebView2PreferredColorScheme.Light;
        // The page's own background instead of a white flash while it loads.
        browser.DefaultBackgroundColor = System.Drawing.ColorTranslator.FromHtml(news ? (dark ? "#1B1F27" : "#F3F7FC") : (dark ? "#000000" : "#FFFFFF"));
    }

    // The user switched the chart between light and dark: draw it again if it is open.
    public void ChartColoursChanged()
    {
        DropKept();
        if (View != View.Weather || _browser is not { CoreWebView2: not null } browser) return;
        SetPageColours(browser);
        Reload();
    }

    // Closes the browser, which frees its memory and processes.
    private void ClosePage()
    {
        var browser = _browser;
        _browser = null;
        _loaded = false;
        End(browser);
    }

    private void End(WebView2? browser)
    {
        if (browser == null) return;
        Browser.Children.Remove(browser);
        browser.Dispose();
    }

    // Puts the browser with the weather aside when the window closes.
    private void KeepPage()
    {
        DropKept();
        _kept = _browser;
        _browser = null;
        // The news may be shown meanwhile. While collapsed, the weather keeps its size.
        _kept!.Visibility = Visibility.Collapsed;
        StartCheck();
        RefreshKept();
    }

    // Begins a new round of readings. The first one comes after about four minutes.
    private void StartCheck()
    {
        _freeMemory.Clear();
        _processorLoad.Clear();
        _processorBefore = null;
        _checkPc.Interval = BeforeReadings;
        _checkPc.Start();
    }

    // Reads how busy the PC is. After the fourth reading, it decides whether the weather may stay loaded.
    private void CheckPc()
    {
        _checkPc.Interval = BetweenReadings;
        // The load is the average since the last look, so the first look only starts the measurement.
        var (before, now) = (_processorBefore, Desktop.ProcessorTimes());
        _processorBefore = now;
        if (before is not { } earlier) return;
        _freeMemory.Add(Desktop.FreeMemory());
        _processorLoad.Add(now.LoadSince(earlier));
        if (_freeMemory.Count < 4) return;
        if (Median(_freeMemory) < LeastFreeMemory || Median(_processorLoad) > MostProcessorLoad) { DropKept(); return; }
        StartCheck();
        // The strip normally asks for new forecasts, but it may be hidden too. At most one question an hour is sent.
        App.Feed.UpdateIfDue();

        // The median of four values lies halfway between the two in the middle.
        static double Median(List<int> four) => four.Order().Skip(1).Take(2).Average();
    }
    // Loads the weather that was put aside again if a newer forecast has come out, so that it is up to date when it is opened.
    // An open window is left alone, because the user may just be looking at something.
    private async void RefreshKept()
    {
        if (_kept is not { } browser || _backstage != null || ReferenceEquals(_pageForecast, App.Feed.Latest)) return;
        _pageForecast = App.Feed.Latest;
        try
        {
            // The browser loads a hidden page but doesn't draw it, so opening it would still take seconds. So the page is
            // shown for half a minute in a window of its own, far outside the screens, that never takes the keyboard.
            var stage = _backstage = new Window
            {
                Title = "World (refreshing the weather)", WindowStyle = WindowStyle.ToolWindow, ResizeMode = ResizeMode.NoResize,
                ShowInTaskbar = false, ShowActivated = false, WindowStartupLocation = WindowStartupLocation.Manual,
                Left = -30000, Top = -30000, Width = Math.Max(ActualWidth, MinWidth), Height = Math.Max(ActualHeight, MinHeight),
            };
            Browser.Children.Remove(browser);
            stage.Content = browser;
            browser.Visibility = Visibility.Visible;
            stage.Show();
            browser.CoreWebView2.Reload();
            // Long enough for the chosen view and, after it, the other two.
            await Task.Delay(TimeSpan.FromSeconds(30));
            // It may have been opened, or ended, meanwhile.
            if (_backstage != stage) return;
            LeaveBackstage();
            browser.Visibility = Visibility.Collapsed;
        }
        // The browser has crashed. A new one is started when the weather is opened.
        catch (Exception e) when (e is InvalidOperationException or COMException or NullReferenceException) { DropKept(); }
        // Another forecast may have come out during the half minute.
        RefreshKept();
    }

    // Brings the browser back from the window outside the screens, if it is there, and closes that window.
    private void LeaveBackstage()
    {
        if (_backstage is not { } stage) return;
        _backstage = null;
        var browser = (WebView2?)stage.Content;
        stage.Content = null;
        if (browser != null) Browser.Children.Add(browser);
        stage.Close();
    }
    // Shows the weather that was put aside. False if there is none.
    private bool TakeKept()
    {
        _checkPc.Stop();
        LeaveBackstage();
        if (_kept is not { } browser) return false;
        _kept = null;
        // The browser may have crashed meanwhile; then a new one is started.
        try { SetPageColours(browser); }
        catch (Exception e) when (e is InvalidOperationException or COMException or NullReferenceException)
        {
            End(browser);
            return false;
        }
        _browser = browser;
        _loaded = true;
        browser.Visibility = Visibility.Visible;
        Status.Text = "";
        return true;
    }

    // Ends the browser that was put aside, which frees its memory.
    private void DropKept()
    {
        _checkPc.Stop();
        LeaveBackstage();
        End(_kept);
        _kept = null;
    }

    // Loads the page again, to get the newest forecast or news.
    private void Reload()
    {
        // Without its server, reloading the news page would only show an error, so start both again.
        if (_browser?.CoreWebView2 is not { } core || (View == View.News && !_news.IsRunning)) { ClosePage(); OpenPage(); return; }
        _loaded = false;
        if (View == View.Weather) _pageForecast = App.Feed.Latest;
        Status.Text = LoadingText;
        core.Reload();
    }

    // Collapses the window when its title bar is clicked, like old Winamp. Dragging the title bar still moves it.
    private IntPtr CollapseOnTitleClick(IntPtr window, int message, IntPtr wParam, IntPtr lParam, ref bool handled)
    {
        const int titleBarPressed = 0x00A1, titleBarDoubleClick = 0x00A3, onTitle = 2;
        if (message is not (titleBarPressed or titleBarDoubleClick) || wParam != onTitle) return IntPtr.Zero;
        handled = true;

        // Let Windows do its normal work first: it moves the window along and returns when the button is released.
        // If neither the mouse nor the window has moved by then, it was a click. (A double click would maximize the
        // window, so that is not passed on.)
        bool moved = false;
        if (message == titleBarPressed)
        {
            GetCursorPos(out var mouseBefore);
            var before = Desktop.PlaceOf(this);
            DefWindowProc(window, message, wParam, lParam);
            GetCursorPos(out var mouseAfter);
            var after = Desktop.PlaceOf(this);
            moved = Math.Abs(mouseAfter.X - mouseBefore.X) >= 4 || Math.Abs(mouseAfter.Y - mouseBefore.Y) >= 4 || after != before;
        }
        // Collapse once Windows has finished with this mouse press.
        if (!moved) Dispatcher.BeginInvoke(App.Collapse);
        return IntPtr.Zero;
    }

    // Closing the window only hides it; the app stays next to the clock until "Exit" is chosen there.
    // This also runs when the app ends, so the last place is remembered then too.
    protected override void OnClosing(CancelEventArgs e)
    {
        e.Cancel = true;
        Conceal();
    }

    // Hides the window and remembers where it was.
    public void Conceal()
    {
        RememberPlace();
        Hide();
    }

    // The saved place of the chart or of the news.
    private SavedPlace? Saved
    {
        get => View == View.News ? Settings.Current.NewsPlace : Settings.Current.WindowPlace;
        set { if (View == View.News) Settings.Current.NewsPlace = value; else Settings.Current.WindowPlace = value; }
    }

    // Shows the chart or the news with the size, position and monitor it had when it was last hidden, also after a restart.
    public void ShowInPlace(View view)
    {
        if (view != View)
        {
            // Close the other one first; it keeps its own place.
            if (IsVisible) Conceal();
            View = view;
            if (WindowState != WindowState.Normal) WindowState = WindowState.Normal;
        }
        bool news = view == View.News;
        ViewIcon.Text = news ? "\uE8A1" : "\uE753";
        ViewTitle.Text = news ? "News" : "Weather";
        bool map = WeatherSource.Current?.HasMap == true, forecast = WeatherSource.Current?.HasForecastPage == true;
        PageChoice.Visibility = !news && (map || forecast) ? Visibility.Visible : Visibility.Collapsed;
        ShowMap.Visibility = map ? Visibility.Visible : Visibility.Collapsed;
        ShowForecast.Visibility = forecast ? Visibility.Visible : Visibility.Collapsed;
        // The first time, the news appears in the middle of the monitor on which the strip is.
        if (news && Saved == null)
        {
            var area = StripBand.AreaAt(Settings.Current.StripLeft ?? 0, Settings.Current.StripTop ?? 0);
            int width = Math.Min((int)(1300 * Scale), area.Width), height = Math.Min((int)(900 * Scale), area.Height - (int)(50 * Scale));
            int left = Placement.Middle(width, area), top = area.Top + (int)(45 * Scale);
            Saved = new(left, top, width, height, false);
        }
        // A window that is still maximized or minimized from before is put back correctly by Windows itself.
        if (!IsVisible && WindowState == WindowState.Normal && Saved is { Width: > 0, Height: > 0 } saved)
        {
            // Otherwise WPF would centre the window again when it appears for the first time.
            WindowStartupLocation = WindowStartupLocation.Manual;
            Desktop.Move(this, Placement.Fit(new(saved.Left, saved.Top, saved.Left + saved.Width, saved.Top + saved.Height), Desktop.Monitors()));
            // With the chart, the window is exactly as wide as the chart needs.
            var place = Desktop.PlaceOf(this);
            if (!news) Desktop.Move(this, place with { Right = place.Left + WidthFor(place.Height) });
            if (saved.Maximized) WindowState = WindowState.Maximized;
        }
        bool appears = !IsVisible;
        Show();
        // Back to its former size, which can also be maximized.
        if (WindowState == WindowState.Minimized) SystemCommands.RestoreWindow(this);
        if (appears) _putAt = CurrentPlace().Place;
    }

    // Notes the window's place in the settings. If its monitor was missing and the app had to put it somewhere else, the
    // old place is kept until the user moves the window, so it returns there once the monitor is back.
    private void RememberPlace()
    {
        if (!IsVisible) return;
        var (place, maximized) = CurrentPlace();
        if (place == _putAt && maximized == Saved?.Maximized) return;
        Saved = new(place.Left, place.Top, place.Width, place.Height, maximized);
    }

    // Where the window is. For a maximized or minimized one, this is the place it goes back to.
    private (Area Place, bool Maximized) CurrentPlace() =>
        WindowState == WindowState.Normal ? (Desktop.PlaceOf(this), false) : Desktop.NormalPlaceOf(this);

    // Windows sends this message when the user stops moving or resizing the window. Remembering the place right away
    // means that it isn't lost if the app or the PC stops unexpectedly.
    private IntPtr RememberAfterMove(IntPtr window, int message, IntPtr wParam, IntPtr lParam, ref bool handled)
    {
        const int moveOrResizeEnded = 0x0232;
        if (message == moveOrResizeEnded) RememberPlace();
        return IntPtr.Zero;
    }

    // Uses the tray icon's current picture for the window and taskbar too. Windows gets the same icon as the tray, so the caller
    // must keep it until the next one is set. WPF's own "Icon" property would make a new copy at every change and release it
    // only much later, so that they pile up.
    public void SetIcon(IntPtr icon)
    {
        const int setIcon = 0x0080, small = 0, large = 1;
        IntPtr window = new WindowInteropHelper(this).EnsureHandle();
        SendMessage(window, setIcon, small, icon);
        SendMessage(window, setIcon, large, icon);
    }

    // A recent message, shown at the bottom of the window.
    public void Refresh() => Message.Text = App.Message ?? "";

    // Keyboard control while this window is in use.
    private void KeyPressed(object sender, KeyEventArgs e)
    {
        bool ctrl = Keyboard.Modifiers.HasFlag(ModifierKeys.Control);
        // Ctrl with +, - or 0: larger, smaller or normal text.
        if (ctrl && (e.Key is Key.OemPlus or Key.Add)) Settings.Current.FontSize++;
        else if (ctrl && (e.Key is Key.OemMinus or Key.Subtract)) Settings.Current.FontSize--;
        else if (ctrl && (e.Key is Key.D0 or Key.NumPad0)) Settings.Current.FontSize = Settings.NormalFont;
        else if (e.Key == Key.F5) Reload();
        // Esc: close the settings if they are open, otherwise collapse.
        else if (e.Key == Key.Escape)
        {
            // A news page may have a dialog or menu to close first. It tells the window if it has not.
            if (View == View.News && ReferenceEquals(sender, _browser)) return;
            if (SettingsPanel.IsVisible) ToggleSettings();
            else App.Collapse();
        }
        else return;
        e.Handled = true;
    }

    // Opens or closes the settings panel.
    private void ToggleSettings()
    {
        SettingsPanel.Visibility = SettingsPanel.IsVisible ? Visibility.Collapsed : Visibility.Visible;
        if (SettingsPanel.IsVisible) Settings.Current.CheckStartWithWindows();
    }

    // The buttons in the title bar.
    private void ReloadClicked(object sender, RoutedEventArgs e) => Reload();
    private void SettingsClicked(object sender, RoutedEventArgs e) => ToggleSettings();
    private void CollapseClicked(object sender, RoutedEventArgs e) => App.Collapse();
    private void HideClicked(object sender, RoutedEventArgs e) => Conceal();

    // What the weather page should show, as the end of its address.
    private string ChosenPage => ShowMap.IsChecked == true ? "#map" : ShowForecast.IsChecked == true ? "#forecast" : "#chart";

    // Switches between the graphs, the map and the forecast.
    private void PageChosen(object sender, RoutedEventArgs e) =>
        // This only changes the end of the page's address; nothing that is open already is loaded again.
        _ = _browser?.CoreWebView2?.ExecuteScriptAsync($"location.hash = '{ChosenPage}'");

    // The choice buttons carry the name of the setting's value in their Tag.
    private void ThemeChosen(object sender, RoutedEventArgs e) =>
        Settings.Current.Theme = Enum.Parse<ThemeChoice>((string)((RadioButton)sender).Tag);

    // The shape of the chart: width divided by height. Around it are the title bar and thin margins.
    private static readonly double ChartShape = WeatherSource.Current?.ChartShape ?? 520.0 / 630;
    private const double FrameWidth = 12, FrameHeight = 49;

    // The window width, in screen pixels, that fits a window height, and the other way round.
    private int WidthFor(int height) => (int)Math.Round((height - FrameHeight * Scale) * ChartShape + FrameWidth * Scale);
    private int HeightFor(int width) => (int)Math.Round((width - FrameWidth * Scale) / ChartShape + FrameHeight * Scale);
    private double Scale => VisualTreeHelper.GetDpi(this).DpiScaleX;

    // While the user drags an edge, the other direction follows, so that there is never empty space beside the chart.
    private IntPtr KeepShape(IntPtr window, int message, IntPtr wParam, IntPtr lParam, ref bool handled)
    {
        const int resizing = 0x0214, left = 1, right = 2, topLeft = 4, bottomLeft = 7;
        if (message != resizing || View == View.News) return IntPtr.Zero;
        var place = Marshal.PtrToStructure<Area>(lParam);
        if (wParam == left || wParam == right) place = place with { Bottom = place.Top + HeightFor(place.Width) };
        else if (wParam == topLeft || wParam == bottomLeft) place = place with { Left = place.Right - WidthFor(place.Height) };
        else place = place with { Right = place.Left + WidthFor(place.Height) };
        Marshal.StructureToPtr(place, lParam, false);
        handled = true;
        return 1;
    }

    // A window without a standard title bar would cover the taskbar when maximized. Windows asks for the maximized
    // size with this message; answer with the part of the monitor that is not taken by the taskbar.
    private IntPtr MaximizeInsideTaskbar(IntPtr window, int message, IntPtr wParam, IntPtr lParam, ref bool handled)
    {
        const int askSizeLimits = 0x0024;
        if (message != askSizeLimits) return IntPtr.Zero;
        var screen = System.Windows.Forms.Screen.FromHandle(window);
        var limits = Marshal.PtrToStructure<SizeLimits>(lParam);
        // As high as the monitor allows. The chart is only as wide as it needs to be, in the middle.
        limits.MaxWidth = View == View.News ? screen.WorkingArea.Width : Math.Min(screen.WorkingArea.Width, WidthFor(screen.WorkingArea.Height));
        limits.MaxX = screen.WorkingArea.Left - screen.Bounds.Left + (screen.WorkingArea.Width - limits.MaxWidth) / 2;
        limits.MaxY = screen.WorkingArea.Top - screen.Bounds.Top;
        limits.MaxHeight = screen.WorkingArea.Height;
        Marshal.StructureToPtr(limits, lParam, false);
        return IntPtr.Zero;
    }

    // The part of Windows' answer form (MINMAXINFO) up to the fields filled in above.
    [StructLayout(LayoutKind.Sequential)]
    private struct SizeLimits { public int Reserved1, Reserved2, MaxWidth, MaxHeight, MaxX, MaxY; }

    // Declarations of the Windows functions used for the icon and the click on the title bar.
    private record struct Point(int X, int Y);
    [DllImport("user32.dll", EntryPoint = "SendMessageW")] private static extern IntPtr SendMessage(IntPtr window, int message, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] private static extern bool GetCursorPos(out Point point);
    [DllImport("user32.dll", EntryPoint = "DefWindowProcW")] private static extern IntPtr DefWindowProc(IntPtr window, int message, IntPtr wParam, IntPtr lParam);
}
