# Builds the ZIP file for a GitHub release: the app as one file with .NET built in, and the news feed.
# Only files that are committed to git are used, so local parts such as a weather source of your own are never included.
# Run it with PowerShell 7 in the project folder. The result is publish\World-<version>.zip. Nothing is uploaded.
$ErrorActionPreference = 'Stop'
# Makes the script stop when "git" or "dotnet" reports a failure, too.
$PSNativeCommandUseErrorActionPreference = $true

$version = ([xml](Get-Content "$PSScriptRoot\World.csproj")).Project.PropertyGroup.Version
$output = "$PSScriptRoot\publish"
$source = "$output\source"
$folder = "$output\World"
$zip = "$output\World-$version.zip"

# WARNING: deletes the results of the previous run, so that no old file gets into the ZIP. The path is fixed and lies
# within this project; the "publish" folder contains nothing but such results.
if (Test-Path $output) { Remove-Item $output -Recurse -Force }
New-Item -ItemType Directory $source, $folder | Out-Null

# A clean copy of the last commit.
git -C $PSScriptRoot archive --format=zip -o "$output\source.zip" HEAD
Expand-Archive "$output\source.zip" $source

dotnet publish "$source\World.csproj" -c Release -r win-x64 --self-contained -o $folder `
    -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true -p:EnableCompressionInSingleFile=true -p:DebugType=none
Copy-Item "$source\my-news-feed" $folder -Recurse
Remove-Item "$folder\my-news-feed\tests" -Recurse
Copy-Item "$source\LICENSE" $folder

# Stop if a part is missing.
foreach ($part in 'World.exe', 'my-news-feed\pyproject.toml', 'my-news-feed\news_feed\main.py') {
    if (-not (Test-Path "$folder\$part")) { throw "The release is incomplete: $part is missing. Look for errors in the build output above." }
}

# The ZIP contains one folder, "World", so that unpacking it doesn't scatter files.
Compress-Archive $folder $zip
Get-ChildItem $folder -Recurse -File | ForEach-Object { '{0,8:n1} MB  {1}' -f ($_.Length / 1MB), $_.FullName.Substring($output.Length + 1) }
"Created $zip"
"SHA-256: $((Get-FileHash $zip).Hash.ToLower())"
