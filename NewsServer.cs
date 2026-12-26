// Runs the news feed's own small web server (the Python program in the "my-news-feed" folder) as long as World runs.
// It answers only to this PC. It ends by itself when World ends, because its input line is closed then.
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.Sockets;

namespace World;

// A problem whose message can be shown to the user as it is.
public sealed class NewsProblem(string message) : Exception(message);

public sealed class NewsServer
{
    private static readonly HttpClient Web = new() { Timeout = TimeSpan.FromSeconds(5) };
    private readonly Queue<string> _log = new();
    private Process? _process;
    // The address of the server while it runs, such as "http://127.0.0.1:50123".
    private string _address = "";
    // Only for the nightly refresh, whose answer comes when everything is done: up to an hour if there are many sites.
    private static readonly HttpClient Patient = new() { Timeout = TimeSpan.FromHours(3) };

    public bool IsRunning => _process is { HasExited: false };

    // Starts the server, unless it still runs, and returns its address once it answers.
    public Task<string> StartAsync()
        => _starting is { IsCompleted: false } ? _starting : _starting = LaunchAsync();

    // A start that is under way, so that the window and the nightly refresh never start two servers.
    private Task<string>? _starting;

    private async Task<string> LaunchAsync()
    {
        if (_process is { HasExited: false }) return _address;
        string folder = FindFolder(), python = Path.Combine(folder, ".venv", "Scripts", "python.exe");
        if (!File.Exists(python)) throw new NewsProblem($"The news needs its Python libraries. The README in {folder} says how to install them.");

        int port = FreePort();
        var start = new ProcessStartInfo(python, "-m news_feed.main")
        {
            WorkingDirectory = folder, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
        };
        // The first tells the server where to listen, the second to end when World closes its input line.
        start.Environment["MY_NEWS_FEED_PORT"] = port.ToString();
        start.Environment["MY_NEWS_FEED_OWNED"] = "1";
        start.Environment["PYTHONUTF8"] = "1";

        var process = Process.Start(start) ?? throw new NewsProblem("The news server could not be started.");
        _process = process;
        _address = $"http://127.0.0.1:{port}";
        // Its messages must be read, or it would stop once the line is full. The last ones help to explain a failure.
        process.OutputDataReceived += (_, _) => { };
        process.ErrorDataReceived += (_, e) => { if (e.Data != null) lock (_log) { _log.Enqueue(e.Data); if (_log.Count > 5) _log.Dequeue(); } };
        process.BeginOutputReadLine();
        process.BeginErrorReadLine();

        // Ask until it answers, for at most 40 seconds: the first start after an update is slow.
        for (var waited = Stopwatch.StartNew(); waited.Elapsed.TotalSeconds < 40; await Task.Delay(150))
        {
            if (process.HasExited) break;
            if (await IsBusy(process) != null) return _address;
        }
        Stop(process);
        string details; lock (_log) details = string.Join(" ", _log);
        throw new NewsProblem($"The news server did not start. Press F5 to try again. (Details: {details})");
    }

    // Starts the server ahead of time, so that the news opens at once later. A problem is explained when the user opens it.
    public async void Prepare()
    {
        try { await StartAsync(); }
        catch (Exception e) when (e is NewsProblem or InvalidOperationException or IOException or System.ComponentModel.Win32Exception) { }
    }

    // Collects and sorts the articles of all sites, also while the window is closed. Returns whether it was carried out.
    public async Task<bool> RefreshAllAsync()
    {
        try
        {
            string address = await StartAsync();
            // The user is refreshing at this very moment, so there is nothing to do now.
            if (_process is not { } process || await IsBusy(process) != false) return false;
            using var answer = await Patient.GetAsync(address + "/refresh-all");
            return answer.IsSuccessStatusCode;
        }
        // Whatever went wrong, the next attempt follows in an hour. An error that got past this point would end the nightly
        // refreshes until World is restarted. The news page itself shows what went wrong with a site.
        catch (Exception) { return false; }
        finally { RestartIfDue(); }
    }

    // Set by the window: whether it shows the news now.
    public Func<bool> WindowOpen { get; set; } = () => false;

    // Sorting articles loads the AI's libraries, which keep over 100 MB until the server ends. So it is restarted once
    // nobody is using it. Call this after a refresh and when the news window was closed.
    // If the AI is still working then, this waits until it has finished, so that no work is cut off.
    public async void RestartIfDue()
    {
        if (_waitingToRestart || _process is not { } process) return;
        _waitingToRestart = true;
        try
        {
            while (await StatusOf(process) is { } status)
            {
                // The news is open again, or the server was already replaced. The next closing of the window comes back here.
                if (WindowOpen() || process != _process) return;
                if (!status.Contains(Busy))
                {
                    if (!status.Contains("\"ai_loaded\":true")) return;
                    Stop(process);
                    Prepare();
                    return;
                }
                // Only while there is work under way: look again in a few seconds.
                await Task.Delay(TimeSpan.FromSeconds(5));
            }
        }
        catch (InvalidOperationException) { }
        finally { _waitingToRestart = false; }
    }
    private bool _waitingToRestart;

    // Whether the server is collecting or sorting articles. Nothing is returned if it doesn't answer.
    private async Task<bool?> IsBusy(Process process) => (await StatusOf(process))?.Contains(Busy);
    private const string Busy = "\"busy\":true";

    // Asks the server what it is doing. Nothing is returned if it doesn't answer.
    private async Task<string?> StatusOf(Process process)
    {
        try { return process.HasExited ? null : await Web.GetStringAsync(_address + "/refresh-status"); }
        catch (Exception e) when (e is HttpRequestException or TaskCanceledException) { return null; }
    }

    // Ends the server by closing its input line. If it hangs, it is ended by force together with its helper process.
    private async void Stop(Process process)
    {
        if (process == _process) _process = null;
        try
        {
            process.StandardInput.Close();
            using var patience = new CancellationTokenSource(3000);
            try { await process.WaitForExitAsync(patience.Token); }
            // WARNING: ends a program by force. It is always the one that this class started itself.
            catch (OperationCanceledException) { process.Kill(true); }
            process.Dispose();
        }
        // It ended by itself in the meantime.
        catch (Exception e) when (e is InvalidOperationException or IOException or System.ComponentModel.Win32Exception) { }
    }

    // Finds the "my-news-feed" folder: next to the program or in one of the folders above it.
    private static string FindFolder()
    {
        for (var folder = new DirectoryInfo(AppContext.BaseDirectory); folder != null; folder = folder.Parent)
            if (File.Exists(Path.Combine(folder.FullName, "my-news-feed", "news_feed", "main.py"))) return Path.Combine(folder.FullName, "my-news-feed");
        throw new NewsProblem("The \"my-news-feed\" folder was not found. It belongs in the World folder.");
    }

    // Asks Windows for a port number that no other program uses.
    private static int FreePort()
    {
        using var probe = new TcpListener(IPAddress.Loopback, 0);
        probe.Start();
        return ((IPEndPoint)probe.LocalEndpoint).Port;
    }
}
