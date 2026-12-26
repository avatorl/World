// The user's choices, and the one small file they are kept in.
using System.ComponentModel;
using System.IO;
using System.Runtime.CompilerServices;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace World;

public enum ThemeChoice { Automatic, Dark, Light }

// Where the full window was, in screen pixels. For a maximized window this is the place it goes back to.
public sealed record SavedPlace(int Left, int Top, int Width, int Height, bool Maximized);

public sealed class Settings : INotifyPropertyChanged
{
    // The limits of the text size slider; MainWindow.xaml uses them too.
    public const double SmallestFont = 12, LargestFont = 24, NormalFont = 16;

    private static readonly JsonSerializerOptions Format = new() { WriteIndented = true, Converters = { new JsonStringEnumConverter() } };
    // The app's own folder.
    public static readonly string Folder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "World");
    private static readonly string FilePath = Path.Combine(Folder, "settings.json");

    public static Settings Current { get; private set; } = new();

    // A plain-language message if the settings could not be loaded or saved.
    [JsonIgnore] public string? Problem { get; private set; }

    // True while the settings file could not be read and has not been replaced yet.
    [JsonIgnore] public bool FileIsUnread { get; private set; }

    public event PropertyChangedEventHandler? PropertyChanged;

    // Dark, nearly solid and always on top, like the user's other strips.
    private ThemeChoice _theme = ThemeChoice.Dark;
    private double _fontSize = NormalFont, _transparency = 15;
    private bool _keepSpace = true, _alwaysOnTop = true, _stripCentered = true;
    private int? _stripLeft, _stripTop;
    private SavedPlace? _windowPlace, _newsPlace;

    public ThemeChoice Theme { get => _theme; set => Set(ref _theme, value); }
    public double FontSize { get => _fontSize; set => Set(ref _fontSize, Math.Clamp(Math.Round(value), SmallestFont, LargestFont)); }

    // From 0 (solid) to 100 (clearest glass).
    public double Transparency { get => _transparency; set => Set(ref _transparency, Math.Clamp(value, 0, 100)); }

    // Whether the chart keeps its light colours while the app is dark.
    public bool LightChart { get => _lightChart; set => Set(ref _lightChart, value); }
    private bool _lightChart;

    // Whether other windows open below the strip instead of behind it. See StripBand.cs.
    public bool KeepSpace { get => _keepSpace; set => Set(ref _keepSpace, value); }
    public bool AlwaysOnTop { get => _alwaysOnTop; set => Set(ref _alwaysOnTop, value); }

    // Whether Windows starts the app at sign-in. Kept in Windows' own startup list, not in the settings file.
    [JsonIgnore]
    public bool StartWithWindows
    {
        get => Autostart.IsOn;
        set
        {
            Autostart.Set(value);
            CheckStartWithWindows();
        }
    }

    // Makes the settings panel look again, because the user can also change this in Task Manager.
    public void CheckStartWithWindows() => PropertyChanged?.Invoke(this, new(nameof(StartWithWindows)));

    // Whether the strip stays in the middle of its monitor. Dragging it elsewhere switches this off.
    public bool StripCentered { get => _stripCentered; set => Set(ref _stripCentered, value); }

    // Where the user left the strip, in screen pixels; empty until it has been shown.
    public int? StripLeft { get => _stripLeft; set => Set(ref _stripLeft, value); }
    public int? StripTop { get => _stripTop; set => Set(ref _stripTop, value); }

    // Where the full window was when it was last moved, collapsed or hidden; empty until then.
    public SavedPlace? WindowPlace { get => _windowPlace; set => Set(ref _windowPlace, value); }

    // The same for the news, which needs another shape than the chart.
    public SavedPlace? NewsPlace { get => _newsPlace; set => Set(ref _newsPlace, value); }

    // When all news sites were last refreshed by the nightly job; empty until then.
    public DateTime? NewsRefreshed { get => _newsRefreshed; set => Set(ref _newsRefreshed, value); }
    private DateTime? _newsRefreshed;

    // Loads the saved choices. Without a readable file the normal settings are used.
    public static void Load()
    {
        try
        {
            if (File.Exists(FilePath)) Current = JsonSerializer.Deserialize<Settings>(ReadPatiently(), Format) ?? new();
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException)
        {
            Current = new() { FileIsUnread = true, Problem = $"Your saved settings could not be read, so the normal ones are used. Changing any setting saves a new file. ({FilePath})" };
        }
    }

    // Reads the settings file. Another program, such as a virus scanner, may be using it for a moment, especially right
    // after signing in to Windows. So it is tried up to five times within half a second.
    private static string ReadPatiently()
    {
        for (int attempt = 1; ; attempt++)
            try { return File.ReadAllText(FilePath); }
            catch (Exception e) when (attempt < 5 && e is (IOException or UnauthorizedAccessException)) { Thread.Sleep(100); }
    }

    // WARNING: replaces the app's own settings file. The path is fixed and belongs to this app only, so no other
    // file can be hit. The new text is written next to it first, so a crash halfway cannot damage the old one.
    public void Save()
    {
        try
        {
            Directory.CreateDirectory(Folder);
            File.WriteAllText(FilePath + ".new", JsonSerializer.Serialize(this, Format));
            File.Move(FilePath + ".new", FilePath, overwrite: true);
            Problem = null;
            FileIsUnread = false;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            Problem = $"Your settings could not be saved, so they will be lost when you exit. Check that you can write to {Folder}.";
        }
    }

    // Stores a new value and tells the rest of the app, but only if it really changed.
    private void Set<T>(ref T field, T value, [CallerMemberName] string name = "")
    {
        if (EqualityComparer<T>.Default.Equals(field, value)) return;
        field = value;
        PropertyChanged?.Invoke(this, new(name));
    }
}
