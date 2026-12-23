using System.IO;
using System.Text.Json;

namespace Utility.Models;

public sealed record AppModuleInfo(string Id, string DisplayName, string Tagline, string IconUri);

public sealed record AppLaunchProfile(
    IReadOnlyList<string> EnabledApps,
    bool EnableWidget,
    bool IsStandaloneSingleApp)
{
    public HashSet<string> EnabledSet { get; } = new(EnabledApps, StringComparer.OrdinalIgnoreCase);

    public bool IsEnabled(string appId) => EnabledSet.Contains(appId);
}

public static class AppModuleCatalog
{
    public static readonly IReadOnlyList<AppModuleInfo> All =
    [
        new("konvert",  "Konvert",  "Offline universal file converter",                     "pack://application:,,,/Assets/konvert.ico"),
        new("grappost", "Grappost", "Multi-platform post & media downloader",               "pack://application:,,,/Assets/grappost.ico"),
        new("bgdel",    "BgDel",    "Offline AI background remover",                        "pack://application:,,,/Assets/bgdel.ico"),
        new("kompress", "Kompress", "Universal offline compressor",                         "pack://application:,,,/Assets/kompress.ico"),
        new("edid",     "Edid",     "Offline video, audio, image & PDF editor",             "pack://application:,,,/Assets/edid.ico"),
        new("extrak",   "Extrak",   "Offline OCR, palette, signature, QR & Whisper extractor", "pack://application:,,,/Assets/extrak.ico"),
        new("kyuer",     "Kyuer",     "Offline customizable QR code studio",                    "pack://application:,,,/Assets/kyuer.ico"),
    ];

    public static AppModuleInfo? Find(string id) =>
        All.FirstOrDefault(m => string.Equals(m.Id, id, StringComparison.OrdinalIgnoreCase));

    public static IReadOnlyList<string> AllIds { get; } = All.Select(m => m.Id).ToList();

    public static IReadOnlyList<string> PipelineRequiredApps(string pipelineId) => pipelineId switch
    {
        "sticker-webp" => ["bgdel", "kompress"],
        "pasfoto-red" => ["bgdel", "edid"],
        "pasfoto-blue" => ["bgdel", "edid"],
        "img-compress-pdf" => ["kompress", "konvert"],
        "sig-sign-pdf" => ["extrak", "edid"],
        "vid-silence-10mb" => ["edid", "kompress"],
        "logo-to-qr" => ["bgdel", "kyuer"],
        _ => []
    };

    public static bool IsPipelineAllowed(string pipelineId, IReadOnlySet<string> enabledApps)
    {
        var req = PipelineRequiredApps(pipelineId);
        return req.All(a => enabledApps.Contains(a));
    }

    public static AppLaunchProfile FullProfile() => new(AllIds, EnableWidget: true, IsStandaloneSingleApp: false);

    private static List<string> NormalizeAppList(IEnumerable<string> raw)
    {
        var set = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var item in raw)
        {
            var id = (item ?? "").Trim().ToLowerInvariant();
            if (id == "all")
                return AllIds.ToList();
            if (Find(id) is not null)
                set.Add(id);
        }
        return AllIds.Where(id => set.Contains(id)).ToList();
    }

    public static AppLaunchProfile ResolveProfile(string[] args, string projectRoot)
    {
        bool forceWithWidget = args.Any(a => string.Equals(a, "--with-widget", StringComparison.OrdinalIgnoreCase));
        bool forceNoWidget = args.Any(a => string.Equals(a, "--no-widget", StringComparison.OrdinalIgnoreCase));

        // 1. --only <app>
        var onlyIdx = Array.FindIndex(args, a => string.Equals(a, "--only", StringComparison.OrdinalIgnoreCase));
        if (onlyIdx >= 0 && onlyIdx + 1 < args.Length)
        {
            var single = Find(args[onlyIdx + 1]);
            if (single is not null)
            {
                bool enableWidget = forceWithWidget && !forceNoWidget;
                return new AppLaunchProfile([single.Id], enableWidget, IsStandaloneSingleApp: true);
            }
        }

        // 2. --apps <csv>
        var appsIdx = Array.FindIndex(args, a => string.Equals(a, "--apps", StringComparison.OrdinalIgnoreCase));
        if (appsIdx >= 0 && appsIdx + 1 < args.Length)
        {
            var parsed = NormalizeAppList(args[appsIdx + 1].Split(',', StringSplitOptions.RemoveEmptyEntries));
            if (parsed.Count > 0)
            {
                bool isSingle = parsed.Count == 1;
                bool enableWidget = forceNoWidget ? false : forceWithWidget ? true : parsed.Count > 1;
                return new AppLaunchProfile(parsed, enableWidget, isSingle);
            }
        }

        // 3. apps.json in project root (written by setup.ps1 or export-app.ps1)
        var appsJsonPath = Path.Combine(projectRoot, "apps.json");
        if (File.Exists(appsJsonPath))
        {
            try
            {
                using var doc = JsonDocument.Parse(File.ReadAllText(appsJsonPath));
                var root = doc.RootElement;
                List<string> parsed = [];
                if (root.TryGetProperty("enabled_apps", out var arr) && arr.ValueKind == JsonValueKind.Array)
                {
                    parsed = NormalizeAppList(arr.EnumerateArray()
                        .Where(e => e.ValueKind == JsonValueKind.String)
                        .Select(e => e.GetString() ?? ""));
                }
                if (parsed.Count > 0)
                {
                    bool? cfgWidget = root.TryGetProperty("enable_widget", out var ew) && (ew.ValueKind == JsonValueKind.True || ew.ValueKind == JsonValueKind.False)
                        ? ew.GetBoolean()
                        : null;
                    bool isSingle = parsed.Count == 1;
                    bool enableWidget = forceNoWidget ? false : forceWithWidget ? true : cfgWidget ?? (parsed.Count > 1);
                    return new AppLaunchProfile(parsed, enableWidget, isSingle);
                }
            }
            catch { }
        }

        // 4. Auto-detect installed backend/<app> directories
        var backendDir = Path.Combine(projectRoot, "backend");
        if (Directory.Exists(backendDir))
        {
            var detected = AllIds.Where(id => Directory.Exists(Path.Combine(backendDir, id))).ToList();
            if (detected.Count > 0 && detected.Count < AllIds.Count)
            {
                bool isSingle = detected.Count == 1;
                bool enableWidget = forceNoWidget ? false : forceWithWidget ? true : detected.Count > 1;
                return new AppLaunchProfile(detected, enableWidget, isSingle);
            }
        }

        // 5. Default: full 6-app suite + Desktop Widget
        bool defWidget = !forceNoWidget;
        return new AppLaunchProfile(AllIds, defWidget, IsStandaloneSingleApp: false);
    }
}
