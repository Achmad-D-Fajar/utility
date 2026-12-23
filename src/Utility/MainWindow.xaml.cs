using System.Text.Json;
using System.Windows;
using System.Windows.Input;
using System.Windows.Media.Imaging;
using Utility.Controls;
using Utility.Models;
using Utility.Services;
using Utility.Views;

namespace Utility;

public partial class MainWindow : Window
{
    private readonly UtilityConfigService _configService;
    private readonly UtilityConfig _config;
    private readonly RetroThemeService _themeService;
    private readonly AppLaunchProfile _profile;
    private readonly PythonBridge _bridge = new();

    private readonly KonvertPanel _konvertPanel;
    private readonly GrappostPanel _grappostPanel;
    private readonly BgDelPanel _bgDelPanel;
    private readonly KompressPanel _kompressPanel;
    private readonly EdidPanel _edidPanel;
    private readonly ExtrakPanel _extrakPanel;
    private readonly KyuerPanel _kyuerPanel;
    private JsonDocument? _lastHealth;
    private bool _allowRealClose;

    public event Action? ShowWidgetRequested;
    public event Action? WidgetConfigChanged;
    public event Action? QuickLauncherRequested;
    public event Action? ExitRequested;
    public event Action<string, string>? FileProcessed;

    public MainWindow(UtilityConfigService configService, UtilityConfig config, RetroThemeService themeService, AppLaunchProfile? profile = null)
    {
        _configService = configService;
        _config = config;
        _themeService = themeService;
        _profile = profile ?? AppModuleCatalog.FullProfile();
        InitializeComponent();

        // Hide tabs not in this launch profile
        TabKonvert.Visibility = _profile.IsEnabled("konvert") ? Visibility.Visible : Visibility.Collapsed;
        TabGrappost.Visibility = _profile.IsEnabled("grappost") ? Visibility.Visible : Visibility.Collapsed;
        TabBgDel.Visibility = _profile.IsEnabled("bgdel") ? Visibility.Visible : Visibility.Collapsed;
        TabKompress.Visibility = _profile.IsEnabled("kompress") ? Visibility.Visible : Visibility.Collapsed;
        TabEdid.Visibility = _profile.IsEnabled("edid") ? Visibility.Visible : Visibility.Collapsed;
        TabExtrak.Visibility = _profile.IsEnabled("extrak") ? Visibility.Visible : Visibility.Collapsed;
        TabKyuer.Visibility = _profile.IsEnabled("kyuer") ? Visibility.Visible : Visibility.Collapsed;

        if (_profile.IsStandaloneSingleApp)
        {
            var mod = AppModuleCatalog.Find(_profile.EnabledApps[0]);
            if (mod is not null)
            {
                var bmp = new BitmapImage(new Uri(mod.IconUri));
                Title = mod.DisplayName;
                TitleBarNameText.Text = mod.DisplayName;
                TitleMetaText.Text = mod.Tagline;
                Icon = bmp;
                TitleBarIcon.Source = bmp;
            }
            TabStripPanel.Visibility = Visibility.Collapsed;
            if (!_profile.EnableWidget)
                QuickLauncherBtn.Visibility = Visibility.Collapsed;
        }
        else if (_profile.EnabledApps.Count < AppModuleCatalog.AllIds.Count)
        {
            TitleMetaText.Text = string.Join(" · ", _profile.EnabledApps.Select(id => AppModuleCatalog.Find(id)?.DisplayName ?? id));
        }

        if (!_profile.EnableWidget)
            ShowWidgetBtn.Visibility = Visibility.Collapsed;

        Width = Math.Clamp(config.MainWidth, 760, 1920);
        Height = Math.Clamp(config.MainHeight, 500, 1200);
        WindowStartupLocation = WindowStartupLocation.CenterScreen;

        _konvertPanel = new KonvertPanel(_configService, _config, _bridge, SetStatus);
        _grappostPanel = new GrappostPanel(_configService, _config, _bridge, SetStatus);
        _bgDelPanel = new BgDelPanel(_configService, _config, _bridge, SetStatus);
        _kompressPanel = new KompressPanel(_configService, _config, _bridge, SetStatus);
        _edidPanel = new EdidPanel(_configService, _config, _bridge, SetStatus);
        _extrakPanel = new ExtrakPanel(_configService, _config, _bridge, SetStatus);
        _kyuerPanel = new KyuerPanel(_configService, _config, _bridge, SetStatus);

        _konvertPanel.FileProcessed += (p, tool) => FileProcessed?.Invoke(p, tool);
        _grappostPanel.FileProcessed += (p, tool) => FileProcessed?.Invoke(p, tool);
        _bgDelPanel.FileProcessed += (p, tool) => FileProcessed?.Invoke(p, tool);
        _kompressPanel.FileProcessed += (p, tool) => FileProcessed?.Invoke(p, tool);
        _edidPanel.FileProcessed += (p, tool) => FileProcessed?.Invoke(p, tool);
        _extrakPanel.FileProcessed += (p, tool) => FileProcessed?.Invoke(p, tool);
        _kyuerPanel.FileProcessed += (p, tool) => FileProcessed?.Invoke(p, tool);

        _bgDelPanel.SendToKonvertRequested += async path =>
        {
            SwitchToTab("konvert", "img-img");
            await _konvertPanel.AddFilesAsync([path]);
            SetStatus($"Sent cutout to Konvert: {System.IO.Path.GetFileName(path)}");
        };

        _bgDelPanel.SendToEdidSlateRequested += path =>
        {
            SwitchToTab("edid", null);
            _edidPanel.OpenSlateMode(path, "pas3x4");
            SetStatus($"Sent cutout to Edid Slate: {System.IO.Path.GetFileName(path)}");
        };

        _bgDelPanel.SendToKyuerLogoRequested += path =>
        {
            SwitchToTab("kyuer", null);
            _kyuerPanel.SetLogoPath(path);
            SetStatus($"Sent cutout to Kyuer logo: {System.IO.Path.GetFileName(path)}");
        };

        _extrakPanel.SendQrToKyuerRequested += text =>
        {
            SwitchToTab("kyuer", null);
            _kyuerPanel.LoadUrlOrText(text);
            SetStatus("Loaded decoded QR payload into Kyuer for re-styling.");
        };

        _kyuerPanel.SendToEdidRequested += (pngPath, target) =>
        {
            if (target == "slate")
            {
                SwitchToTab("edid", null);
                _edidPanel.OpenSlateMode(pngPath, "square");
                SetStatus("Placed QR onto Edid Custom Slate.");
            }
            else if (target == "pdf")
            {
                if (_edidPanel.CurrentFileCategory != "pdf" || string.IsNullOrEmpty(_edidPanel.CurrentFilePath))
                {
                    var dlg = new Microsoft.Win32.OpenFileDialog { Title = "Choose PDF to stamp QR code on", Filter = "PDF Files|*.pdf" };
                    if (dlg.ShowDialog(this) != true) return;
                    SwitchToTab("edid", "stamp_sig");
                    _edidPanel.LoadFile(dlg.FileName, "stamp_sig");
                }
                else SwitchToTab("edid", "stamp_sig");
                _edidPanel.ApplyExtractedSignature(pngPath, "pdf");
            }
            else
            {
                if (_edidPanel.CurrentFileCategory != "image" || string.IsNullOrEmpty(_edidPanel.CurrentFilePath))
                {
                    var dlg = new Microsoft.Win32.OpenFileDialog { Title = "Choose image to stamp QR code on", Filter = "Images|*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.tiff" };
                    if (dlg.ShowDialog(this) != true) return;
                    SwitchToTab("edid", "overlay");
                    _edidPanel.LoadFile(dlg.FileName, "overlay");
                }
                else SwitchToTab("edid", "overlay");
                _edidPanel.ApplyExtractedSignature(pngPath, "image");
            }
        };

        _edidPanel.RequestSignatureFromExtrak += targetDesc =>
        {
            _extrakPanel.BeginExtractForEdid(targetDesc);
            SwitchToTab("extrak", "signature");
            SetStatus($"Extrak: extract a signature to stamp in Edid ({targetDesc}).");
        };

        _extrakPanel.StampInEdidRequested += (sigPath, targetKind) =>
        {
            if (targetKind == "return" && !string.IsNullOrEmpty(_edidPanel.CurrentFilePath))
            {
                SwitchToTab("edid", null);
                _edidPanel.ApplyExtractedSignature(sigPath);
                return;
            }
            if (targetKind == "pdf")
            {
                if (_edidPanel.CurrentFileCategory != "pdf" || string.IsNullOrEmpty(_edidPanel.CurrentFilePath))
                {
                    var dlg = new Microsoft.Win32.OpenFileDialog { Title = "Choose PDF to sign / stamp", Filter = "PDF Files|*.pdf" };
                    if (dlg.ShowDialog(this) != true) return;
                    SwitchToTab("edid", "stamp_sig");
                    _edidPanel.LoadFile(dlg.FileName, "stamp_sig");
                }
                else
                {
                    SwitchToTab("edid", "stamp_sig");
                }
                _edidPanel.ApplyExtractedSignature(sigPath, "pdf");
                return;
            }
            if (targetKind == "image")
            {
                if (_edidPanel.CurrentFileCategory != "image" || string.IsNullOrEmpty(_edidPanel.CurrentFilePath))
                {
                    var dlg = new Microsoft.Win32.OpenFileDialog { Title = "Choose image to stamp signature on", Filter = "Images|*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.tiff" };
                    if (dlg.ShowDialog(this) != true) return;
                    SwitchToTab("edid", "overlay");
                    _edidPanel.LoadFile(dlg.FileName, "overlay");
                }
                else
                {
                    SwitchToTab("edid", "overlay");
                }
                _edidPanel.ApplyExtractedSignature(sigPath, "image");
            }
        };

        SwitchToTab(_profile.IsEnabled(config.LastTab) ? config.LastTab : _profile.EnabledApps[0], null);
        SourceInitialized += (_, _) => DesktopPinService.ApplyDwmRetroFrame(this);
        Loaded += async (_, _) => await LoadHealthAsync();
        SizeChanged += (_, _) =>
        {
            if (IsLoaded && WindowState == WindowState.Normal)
            {
                _config.MainWidth = ActualWidth;
                _config.MainHeight = ActualHeight;
                _configService.Save(_config);
            }
        };
        Closing += (_, e) =>
        {
            if (!_allowRealClose && _profile.EnableWidget)
            {
                e.Cancel = true;
                Hide();
                return;
            }
            _konvertPanel.CancelAll();
            _grappostPanel.CancelAll();
            _grappostPanel.SaveHistory();
            _bgDelPanel.CancelAll();
            _kompressPanel.CancelAll();
            _edidPanel.CancelAll();
            _extrakPanel.CancelAll();
            _kyuerPanel.CancelAll();
        };
    }

    public void ForceClose()
    {
        _allowRealClose = true;
        Close();
    }

    public void SetStatus(string msg) => StatusBarText.Text = msg;

    public void SwitchToTab(string tab, string? arg)
    {
        var req = (tab ?? _profile.EnabledApps[0]).ToLowerInvariant();
        if (!_profile.IsEnabled(req)) req = _profile.EnabledApps[0];
        switch (req)
        {
            case "grappost":
                TabGrappost.IsChecked = true;
                PanelHost.Content = _grappostPanel;
                _grappostPanel.ApplyMode(arg);
                _config.LastTab = "grappost";
                break;
            case "bgdel":
                TabBgDel.IsChecked = true;
                PanelHost.Content = _bgDelPanel;
                _bgDelPanel.ApplyPreset(arg);
                _config.LastTab = "bgdel";
                break;
            case "kompress":
                TabKompress.IsChecked = true;
                PanelHost.Content = _kompressPanel;
                _kompressPanel.ApplyPreset(arg);
                _config.LastTab = "kompress";
                break;
            case "edid":
                TabEdid.IsChecked = true;
                PanelHost.Content = _edidPanel;
                _edidPanel.ApplyPreset(arg);
                _config.LastTab = "edid";
                break;
            case "extrak":
                TabExtrak.IsChecked = true;
                PanelHost.Content = _extrakPanel;
                _extrakPanel.ApplyPreset(arg);
                _config.LastTab = "extrak";
                break;
            case "kyuer":
                TabKyuer.IsChecked = true;
                PanelHost.Content = _kyuerPanel;
                _kyuerPanel.ApplyPreset(arg);
                _config.LastTab = "kyuer";
                break;
            default:
                TabKonvert.IsChecked = true;
                PanelHost.Content = _konvertPanel;
                _konvertPanel.ApplyPreset(arg);
                _config.LastTab = "konvert";
                break;
        }
        _configService.Save(_config);
    }

    public async Task HandleDroppedFilesAsync(string targetTab, string[] files, string? arg = null)
    {
        Show();
        if (WindowState == WindowState.Minimized) WindowState = WindowState.Normal;
        Activate();
        if (targetTab == "bgdel")
        {
            SwitchToTab("bgdel", arg);
            _bgDelPanel.AddImages(files);
        }
        else if (targetTab == "kompress")
        {
            SwitchToTab("kompress", arg);
            _kompressPanel.AddFiles(files);
        }
        else if (targetTab == "edid")
        {
            SwitchToTab("edid", arg);
            if (files.Length > 0) _edidPanel.LoadFile(files[0], arg);
        }
        else if (targetTab == "extrak")
        {
            SwitchToTab("extrak", arg);
            if (files.Length > 0) _extrakPanel.LoadFile(files[0], arg);
        }
        else if (targetTab == "kyuer")
        {
            SwitchToTab("kyuer", null);
            if (files.Length > 0)
            {
                var ext = System.IO.Path.GetExtension(files[0]).ToLowerInvariant();
                if (ext == ".csv") await _kyuerPanel.RunBatchCsvAsync(files[0]);
                else _kyuerPanel.SetLogoPath(files[0]);
            }
        }
        else
        {
            SwitchToTab("konvert", arg);
            await _konvertPanel.AddFilesAsync(files);
        }
    }

    public void HandleDroppedUrl(string url, string mode = "video", bool autoStart = false, string? quality = null)
    {
        Show();
        if (WindowState == WindowState.Minimized) WindowState = WindowState.Normal;
        Activate();
        if (string.Equals(mode, "kyuer", StringComparison.OrdinalIgnoreCase))
        {
            SwitchToTab("kyuer", null);
            _kyuerPanel.LoadUrlOrText(url);
            return;
        }
        SwitchToTab("grappost", null);
        _grappostPanel.QueueFromExternal(url, mode, autoStart, quality);
    }

    public void TriggerScreenSnip(string snipPreset)
    {
        var kind = snipPreset switch
        {
            "snip-color" => "color",
            "snip-qr" => "qr",
            _ => "ocr"
        };
        TabExtrak.IsChecked = true;
        PanelHost.Content = _extrakPanel;
        _config.LastTab = "extrak";
        _configService.Save(_config);
        _extrakPanel.RunScreenSnip(kind);
        Show();
        if (WindowState == WindowState.Minimized) WindowState = WindowState.Normal;
        Activate();
    }

    public void OpenSettings()
    {
        var win = new SettingsWindow(_configService, _config, _themeService, _bridge.ProjectRoot, _lastHealth, _profile.EnabledApps) { Owner = IsVisible ? this : null };
        win.ShowDialog();
        if (win.ExitRequested)
        {
            ExitRequested?.Invoke();
            return;
        }
        _konvertPanel.SyncOutputDirLabel();
        _bgDelPanel.SyncOutputDirLabel();
        _kompressPanel.SyncOutputDirLabel();
        _edidPanel.SyncOutputDirLabel();
        _extrakPanel.SyncOutputDirLabel();
        _kyuerPanel.SyncOutputDirLabel();
        WidgetConfigChanged?.Invoke();
    }

    private async Task LoadHealthAsync()
    {
        try
        {
            var doc = await _bridge.RunSingleAsync(["--cmd", "health", "--apps", string.Join(",", _profile.EnabledApps)]);
            if (doc is null) return;
            _lastHealth?.Dispose();
            _lastHealth = doc;
            var root = doc.RootElement;
            var parts = new List<string>();
            if (root.TryGetProperty("konvert", out var k) && k.TryGetProperty("total_formats", out var kf))
                parts.Add($"Konvert ({kf.GetInt32()})");
            if (root.TryGetProperty("grappost", out var g) && g.TryGetProperty("active_engines", out var ga))
                parts.Add($"Grappost ({ga.GetInt32()}/{g.GetProperty("total_engines").GetInt32()})");
            if (root.TryGetProperty("bgdel", out var b) && b.TryGetProperty("cached_count", out var bc))
                parts.Add($"BgDel ({bc.GetInt32()})");
            if (root.TryGetProperty("kompress", out var c) && c.TryGetProperty("active_engines", out var ca))
                parts.Add($"Kompress ({ca.GetInt32()}/{c.GetProperty("total_engines").GetInt32()})");
            if (root.TryGetProperty("edid", out var ed) && ed.TryGetProperty("active_engines", out var ea))
                parts.Add($"Edid ({ea.GetInt32()}/{ed.GetProperty("total_engines").GetInt32()})");
            if (root.TryGetProperty("extrak", out var ex) && ex.TryGetProperty("active_engines", out var xa))
                parts.Add($"Extrak ({xa.GetInt32()}/{ex.GetProperty("total_engines").GetInt32()})");
            if (root.TryGetProperty("kyuer", out var qd) && qd.TryGetProperty("active_engines", out var qa))
                parts.Add($"Kyuer ({qa.GetInt32()}/{qd.GetProperty("total_engines").GetInt32()})");

            if (!_profile.IsStandaloneSingleApp)
                TitleMetaText.Text = parts.Count > 0 ? string.Join(" · ", parts) : "Ready";
            else if (parts.Count > 0)
                TitleMetaText.Text = parts[0];

            if (_profile.IsStandaloneSingleApp)
            {
                var appName = AppModuleCatalog.Find(_profile.EnabledApps[0])?.DisplayName ?? _profile.EnabledApps[0];
                SetStatus($"{appName} ready (100% local).");
            }
            else
            {
                var pairInfo = root.TryGetProperty("konvert", out var kv) && kv.TryGetProperty("total_pairs", out var kp)
                    ? $"{kp.GetInt32()} routes, " : "";
                SetStatus($"{_profile.EnabledApps.Count} tool(s) ready ({pairInfo}local engines).");
            }
        }
        catch (Exception ex)
        {
            TitleMetaText.Text = "Bridge error";
            SetStatus(ex.Message);
        }
    }

    private void Tab_Checked(object sender, RoutedEventArgs e)
    {
        if (PanelHost is null || _konvertPanel is null || _grappostPanel is null || _bgDelPanel is null || _kompressPanel is null || _edidPanel is null || _extrakPanel is null || _kyuerPanel is null || _config is null || _configService is null) return;
        if (sender == TabKonvert) { PanelHost.Content = _konvertPanel; _config.LastTab = "konvert"; }
        else if (sender == TabGrappost) { PanelHost.Content = _grappostPanel; _config.LastTab = "grappost"; }
        else if (sender == TabBgDel) { PanelHost.Content = _bgDelPanel; _config.LastTab = "bgdel"; }
        else if (sender == TabKompress) { PanelHost.Content = _kompressPanel; _config.LastTab = "kompress"; }
        else if (sender == TabEdid) { PanelHost.Content = _edidPanel; _config.LastTab = "edid"; }
        else if (sender == TabExtrak) { PanelHost.Content = _extrakPanel; _config.LastTab = "extrak"; }
        else if (sender == TabKyuer) { PanelHost.Content = _kyuerPanel; _config.LastTab = "kyuer"; }
        _configService.Save(_config);
    }

    private void ShowWidget_Click(object sender, RoutedEventArgs e) => ShowWidgetRequested?.Invoke();
    private void QuickLauncher_Click(object sender, RoutedEventArgs e) => QuickLauncherRequested?.Invoke();
    private void Settings_Click(object sender, RoutedEventArgs e) => OpenSettings();
    private void Minimize_Click(object sender, RoutedEventArgs e) => WindowState = WindowState.Minimized;
    private void Maximize_Click(object sender, RoutedEventArgs e) => WindowState = WindowState == WindowState.Maximized ? WindowState.Normal : WindowState.Maximized;
    private void Hide_Click(object sender, RoutedEventArgs e)
    {
        if (_profile.EnableWidget) Hide();
        else ForceClose();
    }

    private void Window_PreviewKeyDown(object sender, System.Windows.Input.KeyEventArgs e)
    {
        if (_profile.EnableWidget && e.Key == Key.K && (Keyboard.Modifiers & ModifierKeys.Control) == ModifierKeys.Control)
        {
            e.Handled = true;
            QuickLauncherRequested?.Invoke();
        }
    }

    public async Task RunPipelineAsync(string pipelineId, string[]? initialFiles = null)
    {
        string[] files = initialFiles ?? [];
        if (files.Length == 0)
        {
            var filter = pipelineId switch
            {
                "vid-silence-10mb" => "Videos|*.mp4;*.mkv;*.mov;*.avi;*.webm|All files|*.*",
                "sig-sign-pdf" => "Image / PDF scan|*.png;*.jpg;*.jpeg;*.webp;*.pdf",
                _ => "Images|*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.tiff;*.heic|All files|*.*"
            };
            var dlg = new Microsoft.Win32.OpenFileDialog
            {
                Multiselect = pipelineId == "img-compress-pdf",
                Title = $"Select file(s) for pipeline: {pipelineId}",
                Filter = filter
            };
            if (dlg.ShowDialog(IsVisible ? this : null) != true || dlg.FileNames.Length == 0) return;
            files = dlg.FileNames;
        }

        Show();
        if (WindowState == WindowState.Minimized) WindowState = WindowState.Normal;
        Activate();

        var first = files[0];
        var outDir = System.IO.Path.GetDirectoryName(first) ?? Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
        try
        {
            if (pipelineId is "sticker-webp" or "pasfoto-red" or "pasfoto-blue")
            {
                SetStatus($"Pipeline ({pipelineId}): Step 1/2 removing background…");
                var bgOpts = pipelineId == "sticker-webp"
                    ? JsonSerializer.Serialize(new { model = "birefnet-general-lite", bg_mode = "transparent", out_format = "png", decontaminate = true, sticker_outline = 12, outline_color = "#FFFFFF", drop_shadow = true })
                    : JsonSerializer.Serialize(new { model = "birefnet-portrait", bg_mode = "transparent", out_format = "png", decontaminate = true });
                using var d1 = await _bridge.RunSingleAsync(["--cmd", "bgdel-remove", "--src", first, "--out-dir", outDir, "--options", bgOpts]);
                var cutout = d1?.RootElement.TryGetProperty("output_path", out var op1) == true ? op1.GetString() : null;
                if (string.IsNullOrEmpty(cutout)) { SetStatus($"Pipeline failed at BgDel."); return; }

                SetStatus($"Pipeline ({pipelineId}): Step 2/2 finishing…");
                string finalOut;
                if (pipelineId == "sticker-webp")
                {
                    var kOpts = JsonSerializer.Serialize(new { preset = "balanced", output_mode = "webp", strip_metadata = true });
                    using var d2 = await _bridge.RunSingleAsync(["--cmd", "kompress-run", "--src", cutout, "--out-dir", outDir, "--options", kOpts]);
                    finalOut = d2?.RootElement.TryGetProperty("output_path", out var op2) == true ? op2.GetString() ?? "" : "";
                }
                else
                {
                    var col = pipelineId == "pasfoto-red" ? "#DB1514" : "#0B4FA8";
                    var sOpts = JsonSerializer.Serialize(new { width = 354, height = 472, bg_color = col, dpi = 300, media_path = cutout, fit_mode = "cover", output_type = "jpg" });
                    using var d2 = await _bridge.RunSingleAsync(["--cmd", "edid-slate", "--out-dir", outDir, "--options", sOpts]);
                    finalOut = d2?.RootElement.TryGetProperty("output_path", out var op2) == true ? op2.GetString() ?? "" : "";
                }
                if (!string.IsNullOrEmpty(finalOut) && System.IO.File.Exists(finalOut))
                {
                    FileProcessed?.Invoke(finalOut, "Pipeline");
                    SetStatus($"Pipeline done: {System.IO.Path.GetFileName(finalOut)}");
                    System.Diagnostics.Process.Start("explorer.exe", $"/select,\"{finalOut}\"");
                }
            }
            else if (pipelineId == "img-compress-pdf")
            {
                var shrunk = new List<string>();
                for (int i = 0; i < files.Length; i++)
                {
                    SetStatus($"Pipeline: compressing image {i + 1}/{files.Length}…");
                    var kOpts = JsonSerializer.Serialize(new { preset = "balanced", output_mode = "original", strip_metadata = true, keep_smaller_only = true });
                    using var d = await _bridge.RunSingleAsync(["--cmd", "kompress-run", "--src", files[i], "--out-dir", outDir, "--options", kOpts]);
                    if (d?.RootElement.TryGetProperty("output_path", out var op) == true)
                        shrunk.Add(op.GetString() ?? files[i]);
                }
                var outPdf = System.IO.Path.Combine(outDir, $"{System.IO.Path.GetFileNameWithoutExtension(first)}_compact.pdf");
                SetStatus("Pipeline: merging into 1 compact PDF…");
                using var m = await _bridge.RunSingleAsync(["--cmd", "konvert-merge-pdf", "--files-json", JsonSerializer.Serialize(shrunk), "--out-path", outPdf, "--options", "{\"page_size\":\"fit\"}"]);
                var finalOut = m?.RootElement.TryGetProperty("output_path", out var mp) == true ? mp.GetString() ?? outPdf : outPdf;
                if (System.IO.File.Exists(finalOut))
                {
                    FileProcessed?.Invoke(finalOut, "Pipeline");
                    SetStatus($"Pipeline done: {System.IO.Path.GetFileName(finalOut)}");
                    System.Diagnostics.Process.Start("explorer.exe", $"/select,\"{finalOut}\"");
                }
            }
            else if (pipelineId == "sig-sign-pdf")
            {
                SetStatus("Pipeline: extracting transparent signature…");
                using var s = await _bridge.RunSingleAsync(["--cmd", "extrak-run", "--src", first, "--out-dir", outDir, "--options", "{\"op\":\"signature\",\"ink_color\":\"black\",\"sensitivity\":50,\"auto_crop\":true}"]);
                var sigPath = s?.RootElement.TryGetProperty("output_path", out var sp) == true ? sp.GetString() ?? "" : "";
                if (!string.IsNullOrEmpty(sigPath) && System.IO.File.Exists(sigPath))
                {
                    var pdfDlg = new Microsoft.Win32.OpenFileDialog { Title = "Pick PDF to sign with extracted signature", Filter = "PDF Files|*.pdf" };
                    if (pdfDlg.ShowDialog(this) == true)
                    {
                        SwitchToTab("edid", "stamp_sig");
                        _edidPanel.LoadFile(pdfDlg.FileName, "stamp_sig");
                        _edidPanel.ApplyExtractedSignature(sigPath, "pdf");
                    }
                }
            }
            else if (pipelineId == "vid-silence-10mb")
            {
                SetStatus("Pipeline: Step 1/2 removing silence…");
                using var d1 = await _bridge.RunSingleAsync(["--cmd", "edid-run", "--src", first, "--out-dir", outDir, "--options", "{\"op\":\"remove_silence\",\"noise_db\":-30,\"min_silence\":0.5,\"margin_sec\":0.15}"]);
                var midPath = d1?.RootElement.TryGetProperty("output_path", out var op1) == true ? op1.GetString() ?? first : first;
                SetStatus("Pipeline: Step 2/2 compressing to 10 MB…");
                var kOpts = JsonSerializer.Serialize(new { preset = "target", target_bytes = 10 * 1024 * 1024, output_mode = "original", strip_metadata = true });
                using var d2 = await _bridge.RunSingleAsync(["--cmd", "kompress-run", "--src", midPath, "--out-dir", outDir, "--options", kOpts]);
                var finalOut = d2?.RootElement.TryGetProperty("output_path", out var op2) == true ? op2.GetString() ?? "" : "";
                if (!string.IsNullOrEmpty(finalOut) && System.IO.File.Exists(finalOut))
                {
                    FileProcessed?.Invoke(finalOut, "Pipeline");
                    SetStatus($"Pipeline done: {System.IO.Path.GetFileName(finalOut)}");
                    System.Diagnostics.Process.Start("explorer.exe", $"/select,\"{finalOut}\"");
                }
            }
            else if (pipelineId == "logo-to-qr")
            {
                SetStatus("Pipeline: Step 1/2 removing logo background…");
                var bgOpts = JsonSerializer.Serialize(new { model = "birefnet-general-lite", bg_mode = "transparent", out_format = "png", decontaminate = true, auto_crop = true });
                using var d1 = await _bridge.RunSingleAsync(["--cmd", "bgdel-remove", "--src", first, "--out-dir", outDir, "--options", bgOpts]);
                var cutout = d1?.RootElement.TryGetProperty("output_path", out var op1) == true ? op1.GetString() : null;
                if (!string.IsNullOrEmpty(cutout) && System.IO.File.Exists(cutout))
                {
                    SwitchToTab("kyuer", null);
                    _kyuerPanel.SetLogoPath(cutout);
                    SetStatus("Pipeline ready: enter your URL/content in Kyuer and export!");
                }
                else SetStatus("Pipeline failed at BgDel.");
            }
        }
        catch (Exception ex) { SetStatus($"Pipeline error: {ex.Message}"); }
    }

    private void TitleBar_MouseLeftButtonDown(object sender, MouseButtonEventArgs e)
    {
        if (e.ClickCount == 2) WindowState = WindowState == WindowState.Maximized ? WindowState.Normal : WindowState.Maximized;
        else DragMove();
    }
}
