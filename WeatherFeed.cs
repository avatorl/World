// Keeps the forecast on the strip up to date. The numbers come from the connected weather source (WeatherSource.cs). If
// that fails, the strip keeps the last forecast as long as it lasts and says in its tooltip what is wrong.
using System.Net.Http;
using World.Core;

namespace World;

public sealed class WeatherFeed
{
    private bool _busy;
    private DateTime _nextUtc = DateTime.MinValue;

    // The newest forecast, or null until the first one has arrived.
    public Forecast? Latest { get; private set; }

    // A plain-language message while the last attempt failed.
    public string? Problem { get; private set; } = WeatherSource.Current == null ? WeatherSource.Missing : null;

    // Reports that Latest or Problem may have changed.
    public event Action? Changed;

    // Makes the next check happen soon, for example after the PC woke up. The network needs a moment then.
    public void CheckSoon() => _nextUtc = DateTime.UtcNow.AddSeconds(5);

    // Asks for a newer forecast if it is time to: once an hour, or ten minutes after a failure. Forecasts
    // change only a few times a day, so asking more often would only burden the service.
    public async void UpdateIfDue()
    {
        if (_busy || DateTime.UtcNow < _nextUtc || WeatherSource.Current is not { } source) return;
        _busy = true;
        try
        {
            Latest = await source.LoadAsync() ?? Latest;
            Problem = null;
            _nextUtc = DateTime.UtcNow.AddHours(1);
        }
        // No internet, or an answer in an unexpected form. Either way the app carries on and tries again later.
        catch (Exception e)
        {
            Problem = e is HttpRequestException or TaskCanceledException
                ? "The weather could not be updated. Check the internet connection. World tries again every 10 minutes."
                : $"{source.Name} answered in an unexpected way, so the weather could not be updated. (Details: {e.Message})";
            _nextUtc = DateTime.UtcNow.AddMinutes(10);
        }
        finally { _busy = false; }
        Changed?.Invoke();
    }
}
