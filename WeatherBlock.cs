// What the strip shows for one moment: now, or in 3, 6 or 9 hours. The icons are thin outlines in the colour of the text,
// like the app's cloud, drawn on a square of 24 by 24.
using System.Globalization;
using System.Windows;
using System.Windows.Media;
using World.Core;

namespace World;

public sealed record WeatherBlock(string When, string Temperature, string Rain, Geometry Icon)
{
    private const string Cloud = "M7,19 A4.5,4.5 0 0 1 6.6,10 A6,6 0 0 1 18,10.6 A4.2,4.2 0 0 1 17.5,19 Z ";
    private const string HighCloud = "M7,15 A4.5,4.5 0 0 1 6.6,6 A6,6 0 0 1 18,6.6 A4.2,4.2 0 0 1 17.5,15 Z ";
    private const string LowCloud = "M6,20.5 A4,4 0 0 1 5.8,12.5 A5.3,5.3 0 0 1 15.8,13.1 A3.7,3.7 0 0 1 15.5,20.5 Z ";

    private static readonly Dictionary<Sky, Geometry> Icons = new Dictionary<Sky, string>
    {
        [Sky.Clear] = "M12,7.5 A4.5,4.5 0 1 0 12.01,7.5 Z M12,1.5 V4 M12,20 V22.5 M1.5,12 H4 M20,12 H22.5 M4.6,4.6 L6.4,6.4 M17.6,17.6 L19.4,19.4 M4.6,19.4 L6.4,17.6 M17.6,6.4 L19.4,4.6",
        [Sky.ClearNight] = "M20,14.5 A8.5,8.5 0 1 1 9.5,4 A7,7 0 0 0 20,14.5 Z",
        [Sky.PartlyCloudy] = LowCloud + "M12,6.3 A4.2,4.2 0 1 1 19,11.6 M16,0.8 V2.4 M22,8 H23.6 M20.4,3.8 L21.5,2.7",
        [Sky.PartlyCloudyNight] = LowCloud + "M12.6,6.2 A5.6,5.6 0 0 1 16.4,1.8 A5,5 0 0 0 22.6,8.4 A5.6,5.6 0 0 1 19,12.3",
        [Sky.Cloudy] = Cloud,
        [Sky.Fog] = HighCloud + "M4,18.5 H20 M7,22 H17",
        [Sky.Rain] = HighCloud + "M8,18 L6.8,22 M12.6,18 L11.4,22 M17.2,18 L16,22",
        [Sky.Snow] = HighCloud + "M8,17.8 V22.2 M6.1,18.9 L9.9,21.1 M9.9,18.9 L6.1,21.1 M16,17.8 V22.2 M14.1,18.9 L17.9,21.1 M17.9,18.9 L14.1,21.1",
        [Sky.Storm] = HighCloud + "M13.2,14.5 L10,19 H14 L11,23.5",
    }.ToDictionary(icon => icon.Key, icon => Geometry.Parse(icon.Value));

    // Puts the numbers into short words. Rounding can give "-0", which is shown as "0".
    public static WeatherBlock Of(string when, Weather w) => new(when, Whole(w.Temperature) + "°", Whole(w.RainChance) + "%", Icons[w.Sky]);

    // One full sentence for the tooltip and for screen readers.
    public static string Describe(Weather w)
    {
        string sky = w.Sky switch
        {
            Sky.Clear or Sky.ClearNight => "clear",
            Sky.PartlyCloudy or Sky.PartlyCloudyNight => "partly cloudy",
            Sky.Cloudy => "cloudy",
            Sky.Fog => "fog",
            Sky.Rain => "rain",
            Sky.Snow => "snow",
            _ => "thunderstorm",
        };
        return string.Create(CultureInfo.InvariantCulture,
            $"{w.TimeUtc.ToLocalTime():HH:mm}  {sky}, {w.Temperature:0.0} °C, chance of rain or snow {w.RainChance:0}%, clouds {w.Clouds:0}%");
    }

    // How wide the block is on the strip, in WPF units: the gaps in StripWindow.xaml, the icon and the three texts.
    public double WidthOf() => 35 + Theme.WeatherIcon + Measure(When, Theme.SizeWhen, FontWeights.Normal)
        + Measure(Temperature, Settings.Current.FontSize, FontWeights.SemiBold)
        + Measure(Rain, Settings.Current.FontSize, FontWeights.Normal);

    private static readonly FontFamily Font = new("Segoe UI Variable Text, Segoe UI");
    private static double Measure(string text, double size, FontWeight weight) => new FormattedText(text, CultureInfo.InvariantCulture,
        FlowDirection.LeftToRight, new Typeface(Font, FontStyles.Normal, weight, FontStretches.Normal), size, Brushes.Black, 1).WidthIncludingTrailingWhitespace;

    private static string Whole(double value) => ((int)Math.Round(value)).ToString(CultureInfo.InvariantCulture);
}
