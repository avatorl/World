// The place to connect a weather source. World comes without one: the forecasts of most weather services may not be
// passed on in an app, so everybody connects a service whose terms allow their use. README.md has a guide and an example.
using World.Core;

namespace World;

// What World needs to know from a weather source.
public interface IWeatherSource
{
    // The name shown in messages, such as "Example Weather".
    string Name { get; }

    // Gets the forecast, or returns null if there is nothing newer than last time. World calls this once an hour, and
    // ten minutes after a failure. Any exception is shown as a message on the strip's tooltip.
    Task<Forecast?> LoadAsync();

    // The page that opens with a click on the weather: a web address, or a file in the folder "page". Null: no chart.
    string? ChartPage => null;

    // The shape of the chart, width divided by height. The window always keeps it.
    double ChartShape => 520.0 / 630;

    // Whether the page can also show a weather map when "#map" is added to its address, and an overview of the coming hours
    // and days with "#forecast". Each gets a button in the title bar, next to "Graphs", which stands for "#chart".
    bool HasMap => false;
    bool HasForecastPage => false;
}

public static partial class WeatherSource
{
    // The connected source, or null if there is none.
    public static IWeatherSource? Current { get; } = Find();

    private static IWeatherSource? Find()
    {
        IWeatherSource? source = null;
        Connect(ref source);
        return source;
    }

    // Write the other half of this method in a file of your own to connect a source. Without it, this does nothing.
    static partial void Connect(ref IWeatherSource? source);

    public const string Missing = "No weather source is connected yet. README.md explains how to add one.";
}
