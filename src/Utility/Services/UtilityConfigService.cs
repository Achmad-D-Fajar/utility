using System.IO;
using System.Text.Json;
using Utility.Models;

namespace Utility.Services;

public sealed class UtilityConfig
{
    public string ThemeName { get; set; } = "warm-win95";

    // Desktop launcher widget
    public bool WidgetPinToDesktop { get; set; } = true;
    public bool WidgetLockPosition { get; set; }
    public bool AutoStartWithWindows { get; set; } = true;
    public double WidgetLeft { get; set; } = 1494;
    public double WidgetTop { get; set; } = 462;
    public double WidgetWidth { get; set; } = 426;
    public double WidgetHeight { get; set; } = 316;

    // Main window
    public double MainWidth { get; set; } = 1040;
    public double MainHeight { get; set; } = 700;
    public string LastTab { get; set; } = "konvert";

    // Konvert
    public bool KonvertSaveBesideSource { get; set; } = true;
    public string KonvertCustomOutputDir { get; set; } = "";
    public bool KonvertWatchEnabled { get; set; }
    public string KonvertWatchDir { get; set; } = "";
    public string KonvertWatchTargetExt { get; set; } = "jpg";

    // Cross-app
    public bool ExplorerContextMenuEnabled { get; set; } = true;

    // Grappost
    public string GrappostOutputDir { get; set; } = "";
    public bool GrappostPlatformSubfolders { get; set; } = true;
    public string GrappostCookiesMode { get; set; } = "none";
    public string GrappostCookiesBrowser { get; set; } = "chrome";
    public string GrappostCookiesFile { get; set; } = "";

    // BgDel
    public string BgDelModel { get; set; } = "birefnet-general-lite";
    public bool BgDelSaveBesideSource { get; set; } = true;
    public string BgDelCustomOutputDir { get; set; } = "";
    public bool BgDelDecontaminate { get; set; } = true;
    public bool BgDelAlphaMatting { get; set; }
    public bool BgDelAutoCrop { get; set; }
    public string BgDelFormat { get; set; } = "png";
    public string BgDelMode { get; set; } = "transparent";

    // Kompress
    public string KompressPreset { get; set; } = "balanced";
    public double KompressTargetMb { get; set; } = 8.0;
    public string KompressOutputMode { get; set; } = "original";
    public int KompressMaxDim { get; set; }
    public bool KompressStripMetadata { get; set; } = true;
    public bool KompressSaveBesideSource { get; set; } = true;
    public string KompressCustomOutputDir { get; set; } = "";

    // Edid
    public bool EdidSaveBesideSource { get; set; } = true;
    public string EdidCustomOutputDir { get; set; } = "";

    // Extrak
    public bool ExtrakSaveBesideSource { get; set; } = true;
    public string ExtrakCustomOutputDir { get; set; } = "";
    public string ExtrakWhisperModel { get; set; } = "base";
    public string ExtrakWhisperLang { get; set; } = "auto";

    // Kyuer
    public bool KyuerSaveBesideSource { get; set; } = true;
    public string KyuerCustomOutputDir { get; set; } = "";
}

public sealed class GrappostHistoryEntry
{
    public string Url { get; set; } = "";
    public string PlatformLabel { get; set; } = "";
    public string Title { get; set; } = "";
    public string Mode { get; set; } = "video";
    public string Engine { get; set; } = "yt-dlp";
    public string MetaText { get; set; } = "";
    public List<string> Files { get; set; } = [];
    public string Folder { get; set; } = "";
}

public sealed class UtilityConfigService
{
    private static readonly JsonSerializerOptions JsonOptions = new() { WriteIndented = true, PropertyNameCaseInsensitive = true };
    public string AppDataDir { get; }
    private string ConfigPath => Path.Combine(AppDataDir, "config.json");
    private string HistoryPath => Path.Combine(AppDataDir, "grappost-history.json");
    private string WidgetStatePath => Path.Combine(AppDataDir, "widget-state.json");

    public UtilityConfigService()
    {
        AppDataDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Utility");
        Directory.CreateDirectory(AppDataDir);
    }

    public static string DefaultGrappostDir()
    {
        var d = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "Downloads", "Grappost");
        Directory.CreateDirectory(d);
        return d;
    }

    public UtilityConfig Load()
    {
        if (!File.Exists(ConfigPath))
        {
            var cfg = new UtilityConfig
            {
                ThemeName = RetroThemeService.DetectSiblingThemeName(),
                GrappostOutputDir = DefaultGrappostDir()
            };
            Save(cfg);
            return cfg;
        }
        try
        {
            var cfg = JsonSerializer.Deserialize<UtilityConfig>(File.ReadAllText(ConfigPath), JsonOptions) ?? new UtilityConfig();
            if (string.IsNullOrWhiteSpace(cfg.GrappostOutputDir)) cfg.GrappostOutputDir = DefaultGrappostDir();
            return cfg;
        }
        catch
        {
            return new UtilityConfig { GrappostOutputDir = DefaultGrappostDir() };
        }
    }

    public void Save(UtilityConfig cfg)
    {
        Directory.CreateDirectory(AppDataDir);
        File.WriteAllText(ConfigPath, JsonSerializer.Serialize(cfg, JsonOptions));
    }

    public string BuildGrappostSettingsJson(UtilityConfig cfg) =>
        JsonSerializer.Serialize(new
        {
            platform_subfolders = cfg.GrappostPlatformSubfolders,
            cookies_mode = cfg.GrappostCookiesMode,
            cookies_browser = cfg.GrappostCookiesBrowser,
            cookies_file = cfg.GrappostCookiesFile
        });

    public List<GrappostHistoryEntry> LoadGrappostHistory()
    {
        if (!File.Exists(HistoryPath)) return [];
        try { return JsonSerializer.Deserialize<List<GrappostHistoryEntry>>(File.ReadAllText(HistoryPath), JsonOptions) ?? []; }
        catch { return []; }
    }

    public void SaveGrappostHistory(IEnumerable<GrappostHistoryEntry> entries)
    {
        try { File.WriteAllText(HistoryPath, JsonSerializer.Serialize(entries.Take(100).ToList(), JsonOptions)); }
        catch { }
    }

    public WidgetWorkspaceState LoadWidgetState()
    {
        if (!File.Exists(WidgetStatePath)) return new WidgetWorkspaceState();
        try { return JsonSerializer.Deserialize<WidgetWorkspaceState>(File.ReadAllText(WidgetStatePath), JsonOptions) ?? new WidgetWorkspaceState(); }
        catch { return new WidgetWorkspaceState(); }
    }

    public void SaveWidgetState(WidgetWorkspaceState state)
    {
        try
        {
            Directory.CreateDirectory(AppDataDir);
            File.WriteAllText(WidgetStatePath, JsonSerializer.Serialize(state, JsonOptions));
        }
        catch { }
    }
}
