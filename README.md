# World

A thin strip at the top of the screen with the date, the time and the weather: now, and in 3, 6 and 9 hours. Click the weather to see a forecast chart, or the date and time to read the news of the last days, sorted and summarised by AI. A personal app for one PC; more services may follow.

**The weather needs a source of your own.** This project contains no code for any weather service, because their terms may not allow passing on their forecasts in an app. Until you [connect one](#connecting-a-weather-source), the strip shows only the date, the time and a cloud. The news works without it.

![The World strip with the date, the time and the weather now and in 3, 6 and 9 hours](images/strip.png)

*The strip at the top of the screen, here with an example weather source connected. Forecast: [meteo.pl](https://www.meteo.pl), ICM, University of Warsaw.*

<img src="images/weather.png" width="520" alt="Example of the weather window with a forecast chart: temperature, rain, pressure, wind, clouds and fog">

**Example only.** *This is how the weather window can look once you have connected a source. The code for this one is not included.*

*Source of the chart: "Prognoza została udostępniona nieodpłatnie przez serwis [meteo.pl](https://www.meteo.pl) prowadzony przez ICM, Uniwersytet Warszawski. Wyniki uzyskano przy użyciu oprogramowania Met Office." (The forecast is made available free of charge by the meteo.pl service run by ICM, University of Warsaw. The results were obtained using Met Office software.)*

![The news window with category filters and three articles, each with a summary and a relevance score](images/news.png)

*Click the date or time: the news. Articles: [NASA](https://www.nasa.gov); summaries by AI.*

## Using it

- **Click the date or time** to open the news, **click the weather** to open the chart. **Drag** the strip to move it. It normally stays in the middle of the screen; dropped near the middle, it snaps back there.
- **Esc**, `^` or a click on the title bar collapses the window to the strip. `X` hides both; the cloud icon next to the clock brings them back.
- The news has its own window size and place. Its pages are described in [my-news-feed](my-news-feed/README.md). It comes with news from NASA, and you can [add your own sites](my-news-feed/README.md#adding-your-own-sites).
- All news sites are refreshed at three o'clock at night, or after the next start if the PC was off. This needs World to be running.
- The weather window always keeps the shape of the chart. Make it larger or smaller by dragging an edge.
- **F5** or the reload button loads the newest forecast. In the news, it reloads the page; `r` collects new articles.
- **Graphs**, **Map** and **Forecast** switch between the chart, a weather map, and the weather now and in the coming hours and days. Map and Forecast are there only if your weather source has them.
- **Light chart** in the settings keeps the chart light while the rest of the app is dark.
- The gear opens the settings: colours, text size, glass, start with Windows, always on top, the strip in the middle, and keeping space for the strip.

The strip moves aside when the strips of ChromeMedia or Claude Session Monitor need the room, and then stands in the middle of the free space. If there is not enough room, it shows fewer hours.

Each weather block shows an icon, the temperature and the chance of rain or snow (blue). Point at the strip for full sentences, the cloud cover, the weekday and the year. The strip checks for a newer forecast once an hour; the chart is loaded when its window opens. After you close the weather window, it stays loaded in the background, so it opens again at once, and it is refreshed when a new forecast comes out. This takes about 600 to 800 MB of memory. Every five minutes World checks how busy the PC is; if less than 25% of the memory is free or the processor is more than 75% busy, it unloads the closed window until you open it again.

## First start

You need Windows 11 and, for the news, [Python](https://www.python.org/downloads/) 3.11 or newer.

1. Download `World-<version>.zip` from the [latest release](../../releases/latest).
2. Right-click the ZIP file and choose **Properties**. If there is an **Unblock** box at the bottom, tick it and click **OK**. Do this only for files from a page you trust.
3. Right-click the ZIP file, choose **Extract All** and pick a folder where the app can stay. Keep the files together.
4. For the news, open PowerShell in that folder and install the libraries:

   ```powershell
   cd my-news-feed
   python -m venv .venv
   .venv\Scripts\python -m pip install -e .
   ```

5. Start `World.exe`. If Windows shows "Windows protected your PC", that is because the app is not signed with a paid certificate. If you downloaded it from this page, click **More info**, then **Run anyway**.
6. For tags and summaries in the news, save a key of an AI service: see [The AI](my-news-feed/README.md#the-ai). The provider charges for its use. Without a key, the news still works, but unsorted.

The app creates its settings and an empty news database by itself. The download has no weather source. To add one, you build the app yourself, as described next.

To update, right-click the icon next to the clock, choose **Exit**, and extract the new ZIP over the old folder. Your settings and articles are kept.

## Connecting a weather source

You need a weather service whose terms allow your use, the project's source code (**Code > Download ZIP** on this page), the [.NET 10 SDK](https://dotnet.microsoft.com/download/dotnet/10.0), and one small file of code. The easiest way is to let an AI coding assistant, such as Claude Code, write it. Open this project in it and ask, for example:

> Read "Connecting a weather source" in README.md and WeatherSource.cs. Then create MyWeather.local.cs, which gets the hourly forecast for *my town* from *this weather service*, and shows *this page* as the chart. First check that the service's terms allow this, and tell me what they ask for, such as naming the source.

This is what such a file looks like. The service in it is made up:

```csharp
// My weather source. World calls LoadAsync once an hour.
using System.Net.Http;
using System.Net.Http.Json;
using World.Core;

namespace World;

public static partial class WeatherSource
{
    // Connects the source below to World.
    static partial void Connect(ref IWeatherSource? source) => source = new MyWeather();
}

public sealed class MyWeather : IWeatherSource
{
    private readonly HttpClient _web = new() { Timeout = TimeSpan.FromSeconds(20) };

    public string Name => "Example Weather";

    // The page that a click on the weather opens. Leave this line out if there is none.
    public string? ChartPage => "https://weather.example.com/chart";

    // One hour in the service's answer. Adjust the names to your service.
    private sealed record Hour(DateTime Time, double Temperature, double RainChance, double Clouds);

    public async Task<Forecast?> LoadAsync()
    {
        var hours = await _web.GetFromJsonAsync<Hour[]>("https://weather.example.com/hourly?lat=52.0&lon=0.0");
        return new Forecast(hours!.Select(h => new Weather(h.Time.ToUniversalTime(), h.Temperature, h.RainChance, h.Clouds, SkyFor(h))));
    }

    // Chooses the icon. There are also icons for night, fog, snow and storm.
    private static Sky SkyFor(Hour h) => h.RainChance >= 50 ? Sky.Rain : h.Clouds >= 75 ? Sky.Cloudy : h.Clouds >= 25 ? Sky.PartlyCloudy : Sky.Clear;
}
```

- Put the file next to `World.csproj`, build with `dotnet build World.csproj -c Release`, and start `bin\Release\net10.0-windows\World.exe`. For the news, install the libraries in this folder too (step 4 above). Git ignores files with `.local.` in their name, so your source, your place and any key stay on your PC.
- Temperatures are in °C; rain chance and clouds are in percent. Hours without data can be left out.
- `ChartPage` can also be a page of your own in a folder named `page`, for example one that shows only part of a website. `ChartShape` sets the shape of the window. If your page can also show a map when `#map` is added to its address, or an overview with `#forecast`, set `HasMap` or `HasForecastPage` to `true` to get the buttons for them.
- `Forecast.SunIsUp` tells whether to use the icons for day or night.

## Good to know

- You are responsible for how you use the app: check that the terms of your weather service, and of each news site you add, allow it.
- If the weather service can't be reached, the strip keeps the last forecast as long as it lasts, and its tooltip says what is wrong.

## Technical details

- Windows 11, .NET 10, WPF. The chart and the news need the Microsoft Edge WebView2 Runtime, which Windows 11 includes; the package `Microsoft.Web.WebView2` connects the app to it.
- The news needs Python; [my-news-feed](my-news-feed/README.md) says how to install its libraries. World keeps the news server running in the background (about 60 MB), so the news opens quickly, and restarts it when the AI has been used, to free memory.
- To move World to another PC: install the .NET 10 Desktop Runtime and Python, install the news libraries, and save the AI key again (it opens only on the PC where it was saved). Copy `my-news-feed/data` to keep the articles and settings.
- Build: `dotnet build World.csproj -c Release`. Tests: `dotnet run -c Release --project Tests`. `make-release.ps1` makes the ZIP file for a release.
- Settings and browser data are in `%APPDATA%\World`.

## Licence

[MIT](LICENSE). This is an independent project, not made or endorsed by ICM, meteo.pl or NASA. The licence covers the program, not the forecasts and articles it shows: those belong to their publishers, who have their own terms.
