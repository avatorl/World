// Tells which version of the program this is. The number comes from the project file (.csproj), so it is written down once.
using System.Reflection;

namespace World;

public static class AppInfo
{
    // For the tray menu and the settings, such as "Version 1.2.0".
    public static string VersionText => $"Version {Assembly.GetExecutingAssembly().GetName().Version?.ToString(3) ?? "unknown"}";
}
