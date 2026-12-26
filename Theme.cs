// Colours, text sizes and the glass effect shared by the main window and the strip.
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;
using System.Windows.Media;
using Microsoft.Win32;

namespace World;

public static class Theme
{
    public static bool IsDark { get; private set; } = true;

    // Sizes in the weather blocks on the strip: "now" and "+3h", and the icon.
    public static double SizeWhen => Math.Round(Settings.Current.FontSize * 0.75);
    public static double WeatherIcon => Math.Round(Settings.Current.FontSize * 1.5);

    // Recalculates everything from the settings. The window and the strip refer to these values by name and change at once.
    public static void Apply()
    {
        var settings = Settings.Current;
        IsDark = settings.Theme switch
        {
            ThemeChoice.Dark => true,
            ThemeChoice.Light => false,
            _ => WindowsUsesDarkApps(),
        };

        var r = Application.Current.Resources;
        r["Text"] = Solid(IsDark ? "#F4F6F9" : "#12161C");
        r["Muted"] = Solid(IsDark ? "#C0C6D0" : "#414957");
        r["Hover"] = Solid(IsDark ? "#26FFFFFF" : "#1F000000");
        r["Badge"] = Solid(IsDark ? "#30FFFFFF" : "#24000000");
        r["Menu"] = Solid(IsDark ? "#23272F" : "#FBFCFE");
        r["Line"] = Solid(IsDark ? "#40FFFFFF" : "#38000000");
        r["Accent"] = Solid(IsDark ? "#3B82C4" : "#9CCBF2");

        // The tint lies over the blurred desktop. The more transparent, the more of the desktop shines through.
        var tint = (Color)ColorConverter.ConvertFromString(IsDark ? "#161A21" : "#F3F7FC");
        tint.A = (byte)(255 * (1 - settings.Transparency / 100 * 0.8));
        r["Tint"] = Frozen(new SolidColorBrush(tint));

        // The Aero shine: a bright upper half that ends in a soft edge.
        Color White(int alpha) => Color.FromArgb((byte)alpha, 255, 255, 255);
        int shine = IsDark ? 1 : 3;
        r["Gloss"] = Frozen(new LinearGradientBrush(
            [new(White(58 * shine), 0), new(White(26 * shine), 0.48), new(White(8 * shine), 0.52), new(White(0), 1)], 90));

        r["SizeTitle"] = settings.FontSize + 1;
        r["SizeBody"] = settings.FontSize;
        r["SizeSmall"] = settings.FontSize - 2;
        r["StripHeight"] = settings.FontSize * 2;
        r["Rain"] = Solid(IsDark ? "#7CC4FF" : "#1B66AE");
        r["SizeWhen"] = SizeWhen;
        r["WeatherIcon"] = WeatherIcon;
    }

    // Turns a window into dark or light blurred glass with rounded corners. Call again after a theme change.
    public static void ApplyGlass(Window window)
    {
        IntPtr handle = new WindowInteropHelper(window).Handle;
        if (handle == IntPtr.Zero) return;
        if (HwndSource.FromHwnd(handle)?.CompositionTarget is { } target) target.BackgroundColor = Colors.Transparent;
        SetAttribute(handle, 20 /* dark mode */, IsDark ? 1 : 0);
        SetAttribute(handle, 33 /* corners */, 2 /* rounded */);
        SetAttribute(handle, 38 /* background */, 3 /* acrylic, Windows 11's blurred glass */);
    }

    // Windows normally turns the glass solid when a window loses focus. This app is mostly looked at while
    // another program has the focus, so tell Windows to keep drawing it as active.
    public static IntPtr KeepGlass(IntPtr window, int message, IntPtr wParam, IntPtr lParam, ref bool handled)
    {
        const int activationChanged = 0x0086;
        if (message != activationChanged || wParam != IntPtr.Zero) return IntPtr.Zero;
        handled = true;
        return DefWindowProc(window, message, 1, lParam);
    }

    // Reads (never changes) the Windows setting "Choose your default app mode".
    private static bool WindowsUsesDarkApps() =>
        Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme", 1) is 0;

    // Makes a plain colour from its code. With eight digits, the first two say how opaque it is.
    private static Brush Solid(string color) => Frozen(new SolidColorBrush((Color)ColorConverter.ConvertFromString(color)));

    // Makes a colour unchangeable, which lets WPF draw it with less work.
    private static Brush Frozen(Brush brush)
    {
        brush.Freeze();
        return brush;
    }

    // Asks Windows to change one detail of how it draws the window. A refusal only affects the look, so it is ignored.
    private static void SetAttribute(IntPtr window, int attribute, int value) =>
        _ = DwmSetWindowAttribute(window, attribute, ref value, sizeof(int));

    // Declarations of the Windows functions used above.
    [DllImport("dwmapi.dll")] private static extern int DwmSetWindowAttribute(IntPtr window, int attribute, ref int value, int size);
    [DllImport("user32.dll", EntryPoint = "DefWindowProcW")] private static extern IntPtr DefWindowProc(IntPtr window, int message, IntPtr wParam, IntPtr lParam);
}
