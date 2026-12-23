using System.Diagnostics;
using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using Utility.Services;

namespace Utility.Views;

public partial class SettingsWindow : Window
{
    private readonly UtilityConfigService _configService;
    private readonly UtilityConfig _config;
    private readonly RetroThemeService _themeService;
    private readonly string _projectRoot;
    private readonly IReadOnlyCollection<string>? _enabledApps;
    private bool _loading;
    public bool ExitRequested { get; private set; }

    public SettingsWindow(UtilityConfigService configService, UtilityConfig config, RetroThemeService themeService, string projectRoot, JsonDocument? health, IReadOnlyCollection<string>? enabledApps = null)
    {
        _configService = configService;
        _config = config;
        _themeService = themeService;
        _projectRoot = projectRoot;
        _enabledApps = enabledApps;
        InitializeComponent();
        SourceInitialized += (_, _) => DesktopPinService.ApplyDwmRetroFrame(this);
        _loading = true;

        ThemeCombo.ItemsSource = _themeService.LoadAvailableThemes();
        ThemeCombo.SelectedValue = _config.ThemeName;
        PinCheck.IsChecked = _config.WidgetPinToDesktop;
        LockCheck.IsChecked = _config.WidgetLockPosition;
        AutoStartCheck.IsChecked = _config.AutoStartWithWindows;
        ExplorerMenuCheck.IsChecked = _config.ExplorerContextMenuEnabled || ExplorerContextMenuService.IsInstalled();
        GrappostDirBox.Text = _config.GrappostOutputDir;
        SubfoldersCheck.IsChecked = _config.GrappostPlatformSubfolders;

        CookiesModeCombo.SelectedIndex = _config.GrappostCookiesMode switch { "browser" => 1, "file" => 2, _ => 0 };
        CookiesBrowserCombo.SelectedIndex = Math.Max(0, CookiesBrowserCombo.Items.Cast<ComboBoxItem>().ToList().FindIndex(i => (string)i.Content == _config.GrappostCookiesBrowser));
        CookiesFileBox.Text = _config.GrappostCookiesFile;
        SyncCookies();

        if (health is not null)
        {
            var r = health.RootElement;
            if (r.TryGetProperty("konvert", out var k) && k.TryGetProperty("engines", out var ke))
                foreach (var e in ke.EnumerateArray())
                    EnginesList.Items.Add($"[Konvert]  {(e.GetProperty("available").GetBoolean() ? "OK " : "OFF")} {e.GetProperty("name").GetString()} — {e.GetProperty("detail").GetString()}");
            if (r.TryGetProperty("grappost", out var g) && g.TryGetProperty("engines", out var ge))
                foreach (var e in ge.EnumerateArray())
                    EnginesList.Items.Add($"[Grappost] {(e.GetProperty("available").GetBoolean() ? "OK " : "OFF")} {e.GetProperty("name").GetString()} — {e.GetProperty("detail").GetString()}");
            if (r.TryGetProperty("bgdel", out var b) && b.TryGetProperty("models", out var bm))
                foreach (var m in bm.EnumerateArray())
                    EnginesList.Items.Add($"[BgDel]    {(m.GetProperty("cached").GetBoolean() ? "CACHED" : "ON-DEMAND")} {m.GetProperty("label").GetString()}");
            if (r.TryGetProperty("kompress", out var c) && c.TryGetProperty("engines", out var ce))
                foreach (var e in ce.EnumerateArray())
                    EnginesList.Items.Add($"[Kompress] {(e.GetProperty("available").GetBoolean() ? "OK " : "OFF")} {e.GetProperty("name").GetString()} — {e.GetProperty("detail").GetString()}");
            if (r.TryGetProperty("edid", out var ed) && ed.TryGetProperty("engines", out var ee))
                foreach (var e in ee.EnumerateArray())
                    EnginesList.Items.Add($"[Edid]     {(e.GetProperty("available").GetBoolean() ? "OK " : "OFF")} {e.GetProperty("name").GetString()} — {e.GetProperty("detail").GetString()}");
            if (r.TryGetProperty("extrak", out var ex))
            {
                if (ex.TryGetProperty("engines", out var xe))
                    foreach (var e in xe.EnumerateArray())
                        EnginesList.Items.Add($"[Extrak]   {(e.GetProperty("available").GetBoolean() ? "OK " : "OFF")} {e.GetProperty("name").GetString()} — {e.GetProperty("detail").GetString()}");
                if (ex.TryGetProperty("whisper_models", out var wm))
                    foreach (var m in wm.EnumerateArray())
                        EnginesList.Items.Add($"[Whisper]  {(m.GetProperty("cached").GetBoolean() ? "CACHED" : "ON-DEMAND")} {m.GetProperty("label").GetString()}");
            }
            if (r.TryGetProperty("kyuer", out var qd) && qd.TryGetProperty("engines", out var qe))
                foreach (var e in qe.EnumerateArray())
                    EnginesList.Items.Add($"[Kyuer]     {(e.GetProperty("available").GetBoolean() ? "OK " : "OFF")} {e.GetProperty("name").GetString()} — {e.GetProperty("detail").GetString()}");
        }
        _loading = false;
    }

    private void SyncCookies()
    {
        if (CookiesModeCombo is null || CookiesBrowserCombo is null || CookiesFilePanel is null) return;
        var m = (CookiesModeCombo.SelectedItem as ComboBoxItem)?.Tag?.ToString() ?? "none";
        CookiesBrowserCombo.Visibility = m == "browser" ? Visibility.Visible : Visibility.Collapsed;
        CookiesFilePanel.Visibility = m == "file" ? Visibility.Visible : Visibility.Collapsed;
    }

    private void Theme_Changed(object sender, SelectionChangedEventArgs e)
    {
        if (_loading || _config is null || _themeService is null || ThemeCombo is null) return;
        if (ThemeCombo.SelectedValue is string n && !string.IsNullOrWhiteSpace(n))
        { _config.ThemeName = n; _themeService.ApplyTheme(n); }
    }

    private void TitleBar_MouseLeftButtonDown(object sender, System.Windows.Input.MouseButtonEventArgs e)
    {
        if (e.LeftButton == System.Windows.Input.MouseButtonState.Pressed) DragMove();
    }

    private void Close_Click(object sender, RoutedEventArgs e) => Close();

    private void Exit_Click(object sender, RoutedEventArgs e)
    {
        ExitRequested = true;
        Close();
    }

    private void CookiesMode_Changed(object sender, SelectionChangedEventArgs e) => SyncCookies();
    private void OpenThemes_Click(object sender, RoutedEventArgs e) => Process.Start("explorer.exe", _themeService.ThemesDir);

    private void BrowseGrappost_Click(object sender, RoutedEventArgs e)
    {
        using var dlg = new System.Windows.Forms.FolderBrowserDialog { SelectedPath = GrappostDirBox.Text };
        if (dlg.ShowDialog() == System.Windows.Forms.DialogResult.OK && !string.IsNullOrWhiteSpace(dlg.SelectedPath))
            GrappostDirBox.Text = dlg.SelectedPath;
    }

    private void PickCookies_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new Microsoft.Win32.OpenFileDialog { Title = "Select Netscape cookies.txt", Filter = "Cookies text (*.txt)|*.txt|All files|*.*" };
        if (dlg.ShowDialog(this) == true) CookiesFileBox.Text = dlg.FileName;
    }

    private void Shortcuts_Click(object sender, RoutedEventArgs e)
    {
        var s = Path.Combine(_projectRoot, "scripts", "create-shortcut.ps1");
        if (!File.Exists(s)) return;
        Process.Start(new ProcessStartInfo("powershell.exe", $"-ExecutionPolicy Bypass -File \"{s}\"") { CreateNoWindow = true, UseShellExecute = false });
        System.Windows.MessageBox.Show(this, "Desktop and Start Menu shortcuts created for Utility.", "Shortcuts", MessageBoxButton.OK, MessageBoxImage.Information);
    }

    private void Save_Click(object sender, RoutedEventArgs e)
    {
        _config.WidgetPinToDesktop = PinCheck.IsChecked == true;
        _config.WidgetLockPosition = LockCheck.IsChecked == true;
        _config.AutoStartWithWindows = AutoStartCheck.IsChecked == true;
        StartupAndTrayService.SetAutoStart(_config.AutoStartWithWindows);
        _config.ExplorerContextMenuEnabled = ExplorerMenuCheck.IsChecked == true;
        ExplorerContextMenuService.SetEnabled(_config.ExplorerContextMenuEnabled, _enabledApps);

        var gd = GrappostDirBox.Text.Trim();
        if (!string.IsNullOrWhiteSpace(gd)) { Directory.CreateDirectory(gd); _config.GrappostOutputDir = gd; }
        _config.GrappostPlatformSubfolders = SubfoldersCheck.IsChecked == true;
        _config.GrappostCookiesMode = (CookiesModeCombo.SelectedItem as ComboBoxItem)?.Tag?.ToString() ?? "none";
        _config.GrappostCookiesBrowser = (CookiesBrowserCombo.SelectedItem as ComboBoxItem)?.Content?.ToString() ?? "chrome";
        _config.GrappostCookiesFile = CookiesFileBox.Text.Trim();
        _configService.Save(_config);
        Close();
    }
}
