using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Media;

namespace Utility.Services;

public sealed class RetroThemeConfig
{
    public string Name { get; set; } = "warm-win95";
    public string DisplayName { get; set; } = "Warm Classic Windows";
    public string Chrome { get; set; } = "#EFE6D5";
    public string Surface { get; set; } = "#FAF5EB";
    public string SurfaceAlt { get; set; } = "#F4ECDC";
    public string Rule { get; set; } = "#DDD0BA";
    public string TitleBarStart { get; set; } = "#6E352C";
    public string TitleBarEnd { get; set; } = "#9C523B";
    public string TitleBarText { get; set; } = "#FFF8EE";
    public string InkPrimary { get; set; } = "#2B2118";
    public string InkMuted { get; set; } = "#6E5E4F";
    public string BevelLight { get; set; } = "#FFFDF7";
    public string BevelDark { get; set; } = "#8C7A64";
    public string BevelOuterDark { get; set; } = "#4A3B2C";
    public string Accent { get; set; } = "#8B3A2B";
    public string AccentText { get; set; } = "#FFF8EE";
    public string SelectionBg { get; set; } = "#E5D4BA";
    public string HoverBg { get; set; } = "#F1E6D2";
    public string FocusRing { get; set; } = "#4A3B2C";
    public string WarningSurface { get; set; } = "#F6E3B4";
    public string WarningBorder { get; set; } = "#9E7328";
    public string OverdueSurface { get; set; } = "#F8E0DC";
    public string OverdueText { get; set; } = "#8F2622";
    public string CompletedInk { get; set; } = "#8A7C6D";
    public string UiFontFamily { get; set; } = "Segoe UI";
    public string MonoFontFamily { get; set; } = "Consolas";
}

public sealed class RetroThemeService : IDisposable
{
    private static readonly JsonSerializerOptions JsonOptions = new() { WriteIndented = true, PropertyNameCaseInsensitive = true };
    public string ThemesDir { get; }
    private readonly FileSystemWatcher? _watcher;
    private System.Threading.Timer? _debounce;
    public RetroThemeConfig CurrentTheme { get; private set; }

    public RetroThemeService(string appDataDir, string initialThemeName)
    {
        ThemesDir = Path.Combine(appDataDir, "themes");
        Directory.CreateDirectory(ThemesDir);
        SeedDefaults();
        CurrentTheme = LoadTheme(initialThemeName);

        try
        {
            _watcher = new FileSystemWatcher(ThemesDir, "*.json")
            {
                NotifyFilter = NotifyFilters.LastWrite | NotifyFilters.FileName | NotifyFilters.Size,
                EnableRaisingEvents = true
            };
            _watcher.Changed += OnThemeFileEvent;
            _watcher.Created += OnThemeFileEvent;
        }
        catch { }
    }

    public static string DetectSiblingThemeName()
    {
        var local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        foreach (var candidate in new[]
        {
            Path.Combine(local, "TableNTaskWidget", "config.json"),
            Path.Combine(local, "Inbox", "config.json")
        })
        {
            try
            {
                if (!File.Exists(candidate)) continue;
                using var doc = JsonDocument.Parse(File.ReadAllText(candidate));
                if (doc.RootElement.TryGetProperty("ThemeName", out var prop))
                {
                    var val = prop.GetString();
                    if (!string.IsNullOrWhiteSpace(val)) return val;
                }
            }
            catch { }
        }
        return "warm-win95";
    }

    private void SeedDefaults()
    {
        foreach (var t in BuiltInThemes())
        {
            var p = Path.Combine(ThemesDir, $"{t.Name}.json");
            if (!File.Exists(p)) File.WriteAllText(p, JsonSerializer.Serialize(t, JsonOptions));
        }
    }

    public IReadOnlyList<RetroThemeConfig> LoadAvailableThemes()
    {
        SeedDefaults();
        var list = new List<RetroThemeConfig>();
        foreach (var file in Directory.GetFiles(ThemesDir, "*.json").OrderBy(x => x, StringComparer.OrdinalIgnoreCase))
        {
            try
            {
                var t = JsonSerializer.Deserialize<RetroThemeConfig>(File.ReadAllText(file), JsonOptions);
                if (t is not null)
                {
                    if (string.IsNullOrWhiteSpace(t.Name)) t.Name = Path.GetFileNameWithoutExtension(file);
                    list.Add(t);
                }
            }
            catch { }
        }
        return list.Count > 0 ? list : [new RetroThemeConfig()];
    }

    public RetroThemeConfig LoadTheme(string name)
    {
        var p = Path.Combine(ThemesDir, $"{name}.json");
        if (File.Exists(p))
        {
            try
            {
                var t = JsonSerializer.Deserialize<RetroThemeConfig>(File.ReadAllText(p), JsonOptions);
                if (t is not null) return t;
            }
            catch { }
        }
        return new RetroThemeConfig();
    }

    public void ApplyTheme(string name) => ApplyTheme(LoadTheme(name));

    public void ApplyTheme(RetroThemeConfig t)
    {
        CurrentTheme = t;
        var res = System.Windows.Application.Current?.Resources;
        if (res is null) return;

        SetBrush(res, "ChromeBrush", t.Chrome);
        SetBrush(res, "SurfaceBrush", t.Surface);
        SetBrush(res, "SurfaceAltBrush", t.SurfaceAlt);
        SetBrush(res, "RuleBrush", t.Rule);
        SetColor(res, "TitleBarStartColor", t.TitleBarStart);
        SetColor(res, "TitleBarEndColor", t.TitleBarEnd);
        SetBrush(res, "TitleBarTextBrush", t.TitleBarText);
        SetBrush(res, "InkPrimaryBrush", t.InkPrimary);
        SetBrush(res, "InkMutedBrush", t.InkMuted);
        SetBrush(res, "BevelLightBrush", t.BevelLight);
        SetBrush(res, "BevelDarkBrush", t.BevelDark);
        SetBrush(res, "BevelOuterDarkBrush", t.BevelOuterDark);
        SetBrush(res, "AccentBrush", t.Accent);
        SetBrush(res, "AccentTextBrush", t.AccentText);
        SetBrush(res, "SelectionBrush", t.SelectionBg);
        SetBrush(res, "HoverBrush", t.HoverBg);
        SetBrush(res, "FocusRingBrush", t.FocusRing);
        SetBrush(res, "WarningSurfaceBrush", t.WarningSurface);
        SetBrush(res, "WarningBorderBrush", t.WarningBorder);
        SetBrush(res, "OverdueSurfaceBrush", t.OverdueSurface);
        SetBrush(res, "OverdueTextBrush", t.OverdueText);
        SetBrush(res, "CompletedInkBrush", t.CompletedInk);

        if (!string.IsNullOrWhiteSpace(t.UiFontFamily)) res["UiFontFamily"] = new System.Windows.Media.FontFamily(t.UiFontFamily);
        if (!string.IsNullOrWhiteSpace(t.MonoFontFamily)) res["MonoFontFamily"] = new System.Windows.Media.FontFamily(t.MonoFontFamily);
    }

    private void OnThemeFileEvent(object sender, FileSystemEventArgs e)
    {
        _debounce?.Dispose();
        _debounce = new System.Threading.Timer(_ =>
        {
            System.Windows.Application.Current?.Dispatcher.BeginInvoke(() =>
            {
                var changed = Path.GetFileNameWithoutExtension(e.Name ?? "");
                if (string.Equals(changed, CurrentTheme.Name, StringComparison.OrdinalIgnoreCase))
                    ApplyTheme(CurrentTheme.Name);
            });
        }, null, 250, Timeout.Infinite);
    }

    private static void SetBrush(ResourceDictionary res, string key, string hex)
    {
        var b = new SolidColorBrush(ParseColor(hex));
        b.Freeze();
        res[key] = b;
    }

    private static void SetColor(ResourceDictionary res, string key, string hex) => res[key] = ParseColor(hex);

    private static System.Windows.Media.Color ParseColor(string hex)
    {
        try { return (System.Windows.Media.Color)System.Windows.Media.ColorConverter.ConvertFromString(hex); }
        catch { return System.Windows.Media.Colors.Gray; }
    }

    public void Dispose()
    {
        _watcher?.Dispose();
        _debounce?.Dispose();
    }

    private static IReadOnlyList<RetroThemeConfig> BuiltInThemes() =>
    [
        new(),
        new()
        {
            Name = "classic-win95", DisplayName = "Classic Windows 95",
            Chrome = "#C0C0C0", Surface = "#FFFFFF", SurfaceAlt = "#ECECEC", Rule = "#B8B8B8",
            TitleBarStart = "#000080", TitleBarEnd = "#1084D0", TitleBarText = "#FFFFFF",
            InkPrimary = "#141414", InkMuted = "#545454", BevelLight = "#FFFFFF", BevelDark = "#808080", BevelOuterDark = "#000000",
            Accent = "#000080", AccentText = "#FFFFFF", SelectionBg = "#D2DEF5", HoverBg = "#EFEFEF", FocusRing = "#000000",
            WarningSurface = "#FFF4CE", WarningBorder = "#8A6D1F", OverdueSurface = "#FDE4E4", OverdueText = "#9E1B1B", CompletedInk = "#767676"
        },
        new()
        {
            Name = "amber-crt", DisplayName = "Amber CRT Terminal",
            Chrome = "#1F1A14", Surface = "#15120E", SurfaceAlt = "#1B1712", Rule = "#3A2F20",
            TitleBarStart = "#4A2E08", TitleBarEnd = "#7A4D10", TitleBarText = "#FFE2A6",
            InkPrimary = "#FFC14D", InkMuted = "#B88C44", BevelLight = "#4B3B24", BevelDark = "#0D0B08", BevelOuterDark = "#050403",
            Accent = "#FFB000", AccentText = "#15120E", SelectionBg = "#342716", HoverBg = "#251E14", FocusRing = "#FFD479",
            WarningSurface = "#3B2B10", WarningBorder = "#C48B22", OverdueSurface = "#3E1A14", OverdueText = "#FF8A65", CompletedInk = "#7A5E30",
            UiFontFamily = "Consolas", MonoFontFamily = "Consolas"
        },
        new()
        {
            Name = "throwback-ryb-aero", DisplayName = "Throwback RYB 85 (Aero Dark)",
            Chrome = "#282A30", Surface = "#1E1F24", SurfaceAlt = "#23252C", Rule = "#3F424B",
            TitleBarStart = "#C8123B", TitleBarEnd = "#A50E32", TitleBarText = "#F4F2E8",
            InkPrimary = "#F4F2E8", InkMuted = "#A9B0C0", BevelLight = "#525662", BevelDark = "#3F424B", BevelOuterDark = "#121318",
            Accent = "#FFD447", AccentText = "#121318", SelectionBg = "#0031A7", HoverBg = "#2E3446", FocusRing = "#00B0EC",
            WarningSurface = "#3B3116", WarningBorder = "#FFD447", OverdueSurface = "#471522", OverdueText = "#FF7A96", CompletedInk = "#7D8496",
            UiFontFamily = "Segoe UI", MonoFontFamily = "Cascadia Mono"
        },
        new()
        {
            Name = "throwback-ryb-contrast", DisplayName = "Throwback RYB 85 (Flat Contrast)",
            Chrome = "#0B1B4D", Surface = "#061030", SurfaceAlt = "#112566", Rule = "#2A52C8",
            TitleBarStart = "#C8123B", TitleBarEnd = "#C8123B", TitleBarText = "#F4F2E8",
            InkPrimary = "#F4F2E8", InkMuted = "#9EB4E8", BevelLight = "#F5C368", BevelDark = "#2A52C8", BevelOuterDark = "#060A18",
            Accent = "#F5C368", AccentText = "#061030", SelectionBg = "#0031A7", HoverBg = "#162E75", FocusRing = "#00B0EC",
            WarningSurface = "#3A2B0E", WarningBorder = "#F5C368", OverdueSurface = "#4A0D20", OverdueText = "#FF7A96", CompletedInk = "#829AD4",
            UiFontFamily = "Segoe UI", MonoFontFamily = "Cascadia Mono"
        }
    ];
}
