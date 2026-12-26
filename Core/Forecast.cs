// A weather forecast: the weather hour by hour, as shown on the strip. Where it comes from is decided in WeatherSource.cs.
namespace World.Core;

public enum Sky { Clear, ClearNight, PartlyCloudy, PartlyCloudyNight, Cloudy, Fog, Rain, Snow, Storm }

// The weather at one hour. Rain chance and clouds are in percent.
public sealed record Weather(DateTime TimeUtc, double Temperature, double RainChance, double Clouds, Sky Sky);

public sealed class Forecast(IEnumerable<Weather> hours)
{
    // If a source has several values per hour, the first one counts.
    private readonly Dictionary<DateTime, Weather> _hours = hours.GroupBy(w => FullHour(w.TimeUtc)).ToDictionary(g => g.Key, g => g.First());

    // The weather at the full hour closest to this moment, or null if the forecast has none for it.
    public Weather? At(DateTime utc) => _hours.GetValueOrDefault(FullHour(utc));

    private static DateTime FullHour(DateTime utc) =>
        new((utc.Ticks + TimeSpan.TicksPerHour / 2) / TimeSpan.TicksPerHour * TimeSpan.TicksPerHour, DateTimeKind.Utc);

    // Whether the sun is above the horizon at a place. Exact to about a quarter of an hour.
    public static bool SunIsUp(DateTime utc, double latitude, double longitude)
    {
        const double degree = Math.PI / 180;
        double tilt = -23.44 * degree * Math.Cos(2 * Math.PI / 365 * (utc.DayOfYear + 10));
        double fromNoon = (utc.TimeOfDay.TotalHours + longitude / 15 - 12) * 15 * degree;
        double height = Math.Sin(latitude * degree) * Math.Sin(tilt) + Math.Cos(latitude * degree) * Math.Cos(tilt) * Math.Cos(fromNoon);
        return height > Math.Sin(-0.8 * degree);
    }
}
