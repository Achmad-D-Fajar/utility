using System.Diagnostics;
using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using Utility.Services;

namespace Utility.Controls;

public partial class KyuerPanel : System.Windows.Controls.UserControl
{
    private readonly UtilityConfigService _configService;
    private readonly UtilityConfig _config;
    private readonly PythonBridge _bridge;
    private readonly Action<string> _setStatus;
    private readonly DispatcherTimer _debounceTimer;
    private readonly string _previewPath;

    private bool _loading = true;
    private string _logoPath = "";
    private string _lastExportPath = "";
    private CancellationTokenSource? _previewCts;
    private CancellationTokenSource? _opCts;

    public event Action<string, string>? FileProcessed;
    public event Action<string, string>? SendToEditRequested; // (pngPath, "pdf" | "image" | "slate")

    public KyuerPanel(UtilityConfigService configService, UtilityConfig config, PythonBridge bridge, Action<string> setStatus)
    {
        _configService = configService;
        _config = config;
        _bridge = bridge;
        _setStatus = setStatus;
        _previewPath = Path.Combine(configService.AppDataDir, "kyuer_preview.png");
        InitializeComponent();

        _debounceTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(220) };
        _debounceTimer.Tick += async (_, _) =>
        {
            _debounceTimer.Stop();
            await RenderPreviewAsync();
        };

        _loading = false;
        SyncOutputDirLabel();
        UpdateSwatches();
        Loaded += (_, _) => SchedulePreview();
    }

    public void SyncOutputDirLabel()
    {
        if (OutputDirLabel is null) return;
        if (string.IsNullOrWhiteSpace(_config.KyuerCustomOutputDir))
            OutputDirLabel.Text = "Ask on export";
        else
            OutputDirLabel.Text = Path.GetFileName(_config.KyuerCustomOutputDir.TrimEnd('\\', '/'));
    }

    public void CancelAll()
    {
        _debounceTimer.Stop();
        _previewCts?.Cancel();
        _opCts?.Cancel();
    }

    public void ApplyPreset(string? arg)
    {
        if (string.IsNullOrWhiteSpace(arg)) return;
        switch (arg.ToLowerInvariant())
        {
            case "wifi":
                SelectByTag(PayloadTypeCombo, "wifi");
                break;
            case "vcard":
                SelectByTag(PayloadTypeCombo, "vcard");
                break;
            case "url":
                SelectByTag(PayloadTypeCombo, "url");
                break;
            case "batch":
                Dispatcher.BeginInvoke(async () => await PromptAndRunBatchAsync());
                return;
        }
        SchedulePreview();
    }

    public void LoadUrlOrText(string text)
    {
        if (string.IsNullOrWhiteSpace(text)) return;
        var t = text.Trim();
        _loading = true;
        if (t.StartsWith("WIFI:", StringComparison.OrdinalIgnoreCase))
        {
            SelectByTag(PayloadTypeCombo, "wifi");
            WifiSsidBox.Text = ExtractWifiField(t, "S");
            WifiPassBox.Text = ExtractWifiField(t, "P");
            var enc = ExtractWifiField(t, "T");
            SelectByTag(WifiEncCombo, string.IsNullOrEmpty(enc) ? "WPA" : enc);
            WifiHiddenCheck.IsChecked = string.Equals(ExtractWifiField(t, "H"), "true", StringComparison.OrdinalIgnoreCase);
        }
        else if (t.StartsWith("mailto:", StringComparison.OrdinalIgnoreCase))
        {
            SelectByTag(PayloadTypeCombo, "email");
            EmToBox.Text = t[7..].Split('?')[0];
        }
        else if (t.StartsWith("tel:", StringComparison.OrdinalIgnoreCase))
        {
            SelectByTag(PayloadTypeCombo, "phone");
            PhNumBox.Text = t[4..];
        }
        else
        {
            SelectByTag(PayloadTypeCombo, "url");
            PayloadTextBox.Text = t;
        }
        SyncPayloadPanels();
        _loading = false;
        SchedulePreview();
    }

    private static string ExtractWifiField(string wifi, string key)
    {
        var marker = $"{key}:";
        var idx = wifi.IndexOf(marker, StringComparison.OrdinalIgnoreCase);
        if (idx < 0) return "";
        idx += marker.Length;
        var sb = new System.Text.StringBuilder();
        for (int i = idx; i < wifi.Length; i++)
        {
            if (wifi[i] == '\\' && i + 1 < wifi.Length) { sb.Append(wifi[++i]); continue; }
            if (wifi[i] == ';') break;
            sb.Append(wifi[i]);
        }
        return sb.ToString();
    }

    public void SetLogoPath(string imagePath)
    {
        if (!File.Exists(imagePath)) return;
        _logoPath = imagePath;
        LogoPathLabel.Text = Path.GetFileName(imagePath);
        _setStatus($"Kyuer logo set: {Path.GetFileName(imagePath)}");
        SchedulePreview();
    }

    public async Task RunBatchCsvAsync(string csvPath)
    {
        if (!File.Exists(csvPath)) return;
        var outDir = !string.IsNullOrWhiteSpace(_config.KyuerCustomOutputDir) && Directory.Exists(_config.KyuerCustomOutputDir)
            ? _config.KyuerCustomOutputDir
            : (Path.GetDirectoryName(csvPath) ?? Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments));

        _opCts?.Cancel();
        _opCts = new CancellationTokenSource();
        var opts = BuildOptionsJson();
        _setStatus($"Kyuer batch: processing {Path.GetFileName(csvPath)}…");
        try
        {
            JsonDocument? finalDoc = null;
            await _bridge.StreamAsync(["--cmd", "kyuer-batch", "--src", csvPath, "--out-dir", outDir, "--options", opts], doc =>
            {
                var ev = doc.RootElement.TryGetProperty("event", out var ep) ? ep.GetString() : "";
                if (ev == "progress")
                {
                    var st = doc.RootElement.TryGetProperty("stage", out var sp) ? sp.GetString() : "";
                    Dispatcher.BeginInvoke(() => _setStatus($"Kyuer batch: {st}"));
                    doc.Dispose();
                }
                else
                {
                    finalDoc?.Dispose();
                    finalDoc = doc;
                }
            }, _opCts.Token);

            if (finalDoc is null) return;
            using (finalDoc)
            {
                var r = finalDoc.RootElement;
                if (r.TryGetProperty("event", out var ep) && ep.GetString() == "done")
                {
                    var dir = r.GetProperty("output_dir").GetString() ?? outDir;
                    var count = r.GetProperty("count").GetInt32();
                    var verified = r.GetProperty("verified_count").GetInt32();
                    _lastExportPath = dir;
                    OpenLastBtn.IsEnabled = true;
                    RevealLastBtn.IsEnabled = true;
                    FileProcessed?.Invoke(dir, "Kyuer Batch");
                    _setStatus($"Kyuer batch done: {count} QR(s), {verified} verified → {dir}");
                    Process.Start("explorer.exe", dir);
                }
                else
                {
                    var err = r.TryGetProperty("error", out var errp) ? errp.GetString() : "Batch failed.";
                    _setStatus($"Kyuer batch error: {err}");
                }
            }
        }
        catch (OperationCanceledException) { }
        catch (Exception ex) { _setStatus($"Kyuer batch error: {ex.Message}"); }
    }

    private string BuildOptionsJson(string? formatOverride = null)
    {
        var ptype = TagOf(PayloadTypeCombo, "url");
        var fields = new Dictionary<string, object?>();
        switch (ptype)
        {
            case "wifi":
                fields["ssid"] = WifiSsidBox.Text;
                fields["password"] = WifiPassBox.Text;
                fields["encryption"] = TagOf(WifiEncCombo, "WPA");
                fields["hidden"] = WifiHiddenCheck.IsChecked == true;
                break;
            case "vcard":
                fields["full_name"] = VcNameBox.Text;
                fields["org"] = VcOrgBox.Text;
                fields["title"] = VcTitleBox.Text;
                fields["phone"] = VcPhoneBox.Text;
                fields["email"] = VcEmailBox.Text;
                fields["url"] = VcUrlBox.Text;
                break;
            case "whatsapp":
                fields["phone"] = WaPhoneBox.Text;
                fields["message"] = WaMsgBox.Text;
                break;
            case "email":
                fields["to"] = EmToBox.Text;
                fields["subject"] = EmSubjBox.Text;
                fields["body"] = EmBodyBox.Text;
                break;
            case "phone":
                fields["phone"] = PhNumBox.Text;
                break;
            case "sms":
                fields["phone"] = SmsNumBox.Text;
                fields["message"] = SmsMsgBox.Text;
                break;
            case "event":
                fields["summary"] = EvTitleBox.Text;
                fields["dtstart"] = EvStartBox.Text;
                fields["dtend"] = EvEndBox.Text;
                fields["location"] = EvLocBox.Text;
                break;
            case "geo":
                fields["lat"] = GeoLatBox.Text;
                fields["lon"] = GeoLonBox.Text;
                break;
            default:
                fields["text"] = PayloadTextBox.Text;
                break;
        }

        var sizeStr = TagOf(ExportSizeCombo, "1024");
        int size = int.TryParse(sizeStr, out var s) ? s : 1024;
        var outFmt = formatOverride ?? TagOf(ExportFormatCombo, "png");

        return JsonSerializer.Serialize(new
        {
            payload_type = ptype,
            fields,
            module_style = TagOf(ModuleStyleCombo, "square"),
            eye_frame_style = TagOf(EyeFrameCombo, "square"),
            eye_pupil_style = TagOf(EyePupilCombo, "square"),
            ec_level = TagOf(EcLevelCombo, "auto"),
            quiet_zone = (int)Math.Round(QuietZoneSlider.Value),
            fg_color = FgColorBox.Text.Trim(),
            gradient_mode = TagOf(GradientCombo, "solid"),
            fg_color2 = FgColor2Box.Text.Trim(),
            bg_color = BgColorBox.Text.Trim(),
            transparent_bg = TransparentBgCheck.IsChecked == true,
            eye_frame_color = EyeFrameColorBox.Text.Trim(),
            eye_pupil_color = EyePupilColorBox.Text.Trim(),
            logo_path = _logoPath,
            logo_scale_pct = (int)Math.Round(LogoScaleSlider.Value),
            logo_clear_modules = true,
            logo_shape = TagOf(LogoShapeCombo, "rounded"),
            logo_bg = TagOf(LogoBgCombo, "white"),
            frame_style = TagOf(FrameStyleCombo, "none"),
            frame_text = FrameTextBox.Text.Trim(),
            frame_color = FrameColorBox.Text.Trim(),
            frame_text_color = FrameTextColorBox.Text.Trim(),
            size,
            dpi = 300,
            out_format = outFmt
        });
    }

    private void SchedulePreview()
    {
        if (_loading || _debounceTimer is null) return;
        UpdateSwatches();
        _debounceTimer.Stop();
        _debounceTimer.Start();
    }

    private async Task RenderPreviewAsync()
    {
        _previewCts?.Cancel();
        _previewCts = new CancellationTokenSource();
        var ct = _previewCts.Token;

        try
        {
            var opts = BuildOptionsJson("png");
            using var doc = await _bridge.RunSingleAsync(["--cmd", "kyuer-preview", "--out-path", _previewPath, "--options", opts], ct);
            if (ct.IsCancellationRequested || doc is null) return;
            var r = doc.RootElement;
            var ev = r.TryGetProperty("event", out var ep) ? ep.GetString() : "";
            if (ev != "preview")
            {
                var err = r.TryGetProperty("error", out var errp) ? errp.GetString() : "Enter content to preview.";
                ScanStatusText.Text = err;
                ScanMetaText.Text = "—";
                ScanWarningText.Visibility = Visibility.Collapsed;
                return;
            }

            if (File.Exists(_previewPath))
            {
                var bmp = new BitmapImage();
                bmp.BeginInit();
                bmp.CacheOption = BitmapCacheOption.OnLoad;
                bmp.CreateOptions = BitmapCreateOptions.IgnoreImageCache;
                bmp.UriSource = new Uri(_previewPath);
                bmp.EndInit();
                bmp.Freeze();
                PreviewImage.Source = bmp;
                PreviewImage.Visibility = Visibility.Visible;
                PreviewPlaceholder.Visibility = Visibility.Collapsed;
            }

            var status = r.TryGetProperty("scan_status", out var ssp) ? ssp.GetString() : "unavailable";
            var ver = r.TryGetProperty("qr_version", out var vp) ? vp.GetInt32() : 0;
            var n = r.TryGetProperty("matrix_size", out var np) ? np.GetInt32() : 0;
            var ec = r.TryGetProperty("ec_level", out var ecp) ? ecp.GetString() : "M";
            var cr = r.TryGetProperty("contrast_ratio", out var crp) ? crp.GetDouble() : 0;
            var warn = r.TryGetProperty("warning", out var wp) ? wp.GetString() : "";

            ScanStatusText.Text = status switch
            {
                "verified" => "✅ Scannable (verified offline)",
                "unreadable" => "❌ Unreadable — adjust style",
                "mismatch" => "⚠ Decoded mismatch",
                _ => "Rendered (scan check unavailable)"
            };
            ScanMetaText.Text = $"V{ver} ({n}×{n}) · EC {ec} · {cr:0.0}:1";
            if (!string.IsNullOrWhiteSpace(warn))
            {
                ScanWarningText.Text = warn;
                ScanWarningText.Visibility = Visibility.Visible;
            }
            else
            {
                ScanWarningText.Visibility = Visibility.Collapsed;
            }
        }
        catch (OperationCanceledException) { }
        catch (Exception ex)
        {
            ScanStatusText.Text = $"Preview error: {ex.Message}";
        }
    }

    private void UpdateSwatches()
    {
        if (FgSwatch is null || BgSwatch is null) return;
        TrySetSwatch(FgSwatch, FgColorBox.Text);
        TrySetSwatch(BgSwatch, TransparentBgCheck.IsChecked == true ? "#00FFFFFF" : BgColorBox.Text);
    }

    private static void TrySetSwatch(Border border, string? hex)
    {
        try
        {
            var col = (System.Windows.Media.Color)System.Windows.Media.ColorConverter.ConvertFromString((hex ?? "").Trim());
            border.Background = new SolidColorBrush(col);
        }
        catch { }
    }

    private void SyncPayloadPanels()
    {
        if (UrlPanel is null) return;
        var t = TagOf(PayloadTypeCombo, "url");
        UrlPanel.Visibility = t == "url" ? Visibility.Visible : Visibility.Collapsed;
        WifiPanel.Visibility = t == "wifi" ? Visibility.Visible : Visibility.Collapsed;
        VCardPanel.Visibility = t == "vcard" ? Visibility.Visible : Visibility.Collapsed;
        WaPanel.Visibility = t == "whatsapp" ? Visibility.Visible : Visibility.Collapsed;
        EmailPanel.Visibility = t == "email" ? Visibility.Visible : Visibility.Collapsed;
        PhonePanel.Visibility = t == "phone" ? Visibility.Visible : Visibility.Collapsed;
        SmsPanel.Visibility = t == "sms" ? Visibility.Visible : Visibility.Collapsed;
        EventPanel.Visibility = t == "event" ? Visibility.Visible : Visibility.Collapsed;
        GeoPanel.Visibility = t == "geo" ? Visibility.Visible : Visibility.Collapsed;
    }

    private static void SelectByTag(System.Windows.Controls.ComboBox cb, string tag)
    {
        for (int i = 0; i < cb.Items.Count; i++)
            if (cb.Items[i] is ComboBoxItem ci && string.Equals(ci.Tag?.ToString(), tag, StringComparison.OrdinalIgnoreCase))
            { cb.SelectedIndex = i; return; }
    }

    private static string TagOf(System.Windows.Controls.ComboBox cb, string fallback) =>
        (cb?.SelectedItem as ComboBoxItem)?.Tag?.ToString() ?? fallback;

    private void PayloadType_Changed(object sender, SelectionChangedEventArgs e)
    {
        SyncPayloadPanels();
        SchedulePreview();
    }

    private void Option_TextChanged(object sender, TextChangedEventArgs e) => SchedulePreview();
    private void Option_SelectionChanged(object sender, SelectionChangedEventArgs e) => SchedulePreview();
    private void Option_CheckChanged(object sender, RoutedEventArgs e) => SchedulePreview();

    private void Option_SliderChanged(object sender, RoutedPropertyChangedEventArgs<double> e)
    {
        if (QuietZoneLabel is not null) QuietZoneLabel.Text = $"{(int)Math.Round(QuietZoneSlider.Value)} mod";
        if (LogoScaleLabel is not null) LogoScaleLabel.Text = $"{(int)Math.Round(LogoScaleSlider.Value)}%";
        SchedulePreview();
    }

    private void QuickFg_Click(object sender, RoutedEventArgs e)
    {
        if (sender is System.Windows.Controls.Button b && b.Tag is string hex)
            FgColorBox.Text = hex;
    }

    private void StylePreset_Click(object sender, RoutedEventArgs e)
    {
        if (sender is not System.Windows.Controls.Button b || b.Tag is not string preset) return;
        _loading = true;
        switch (preset)
        {
            case "classic":
                SelectByTag(ModuleStyleCombo, "square");
                SelectByTag(EyeFrameCombo, "square");
                SelectByTag(EyePupilCombo, "square");
                SelectByTag(GradientCombo, "solid");
                FgColorBox.Text = "#111111"; BgColorBox.Text = "#FFFFFF";
                TransparentBgCheck.IsChecked = false;
                EyeFrameColorBox.Text = ""; EyePupilColorBox.Text = "";
                SelectByTag(FrameStyleCombo, "none");
                break;
            case "modern":
                SelectByTag(ModuleStyleCombo, "rounded");
                SelectByTag(EyeFrameCombo, "leaf");
                SelectByTag(EyePupilCombo, "circle");
                SelectByTag(GradientCombo, "linear_diag");
                FgColorBox.Text = "#0B4FA8"; FgColor2Box.Text = "#6D28D9";
                BgColorBox.Text = "#FFFFFF"; TransparentBgCheck.IsChecked = false;
                EyeFrameColorBox.Text = "#0B4FA8"; EyePupilColorBox.Text = "#6D28D9";
                SelectByTag(FrameStyleCombo, "card"); FrameTextBox.Text = "SCAN ME"; FrameColorBox.Text = "#0B4FA8"; FrameTextColorBox.Text = "#FFFFFF";
                break;
            case "dots":
                SelectByTag(ModuleStyleCombo, "dots");
                SelectByTag(EyeFrameCombo, "circle");
                SelectByTag(EyePupilCombo, "circle");
                SelectByTag(GradientCombo, "radial");
                FgColorBox.Text = "#0E7C5B"; FgColor2Box.Text = "#0B4FA8";
                BgColorBox.Text = "#FFFFFF"; TransparentBgCheck.IsChecked = false;
                EyeFrameColorBox.Text = "#0E7C5B"; EyePupilColorBox.Text = "#0E7C5B";
                SelectByTag(FrameStyleCombo, "badge"); FrameTextBox.Text = "OPEN LINK"; FrameColorBox.Text = "#0E7C5B"; FrameTextColorBox.Text = "#FFFFFF";
                break;
            case "wifi-card":
                SelectByTag(PayloadTypeCombo, "wifi");
                SyncPayloadPanels();
                SelectByTag(ModuleStyleCombo, "rounded");
                SelectByTag(EyeFrameCombo, "rounded");
                SelectByTag(EyePupilCombo, "rounded");
                SelectByTag(GradientCombo, "solid");
                FgColorBox.Text = "#1E293B"; BgColorBox.Text = "#FFFFFF"; TransparentBgCheck.IsChecked = false;
                EyeFrameColorBox.Text = "#0B4FA8"; EyePupilColorBox.Text = "#0B4FA8";
                SelectByTag(FrameStyleCombo, "card"); FrameTextBox.Text = "JOIN WI-FI"; FrameColorBox.Text = "#0B4FA8"; FrameTextColorBox.Text = "#FFFFFF";
                break;
            case "dark-neon":
                SelectByTag(ModuleStyleCombo, "rounded");
                SelectByTag(EyeFrameCombo, "leaf");
                SelectByTag(EyePupilCombo, "diamond");
                SelectByTag(GradientCombo, "linear_h");
                FgColorBox.Text = "#22D3EE"; FgColor2Box.Text = "#A78BFA";
                BgColorBox.Text = "#0F172A"; TransparentBgCheck.IsChecked = false;
                EyeFrameColorBox.Text = "#22D3EE"; EyePupilColorBox.Text = "#F472B6";
                SelectByTag(FrameStyleCombo, "bottom_bar"); FrameTextBox.Text = "SCAN HERE"; FrameColorBox.Text = "#1E293B"; FrameTextColorBox.Text = "#22D3EE";
                break;
            case "transparent":
                SelectByTag(ModuleStyleCombo, "classy");
                SelectByTag(EyeFrameCombo, "rounded");
                SelectByTag(EyePupilCombo, "rounded");
                SelectByTag(GradientCombo, "solid");
                FgColorBox.Text = "#111111";
                TransparentBgCheck.IsChecked = true;
                EyeFrameColorBox.Text = ""; EyePupilColorBox.Text = "";
                SelectByTag(FrameStyleCombo, "none");
                break;
        }
        _loading = false;
        SchedulePreview();
    }

    private void PickLogo_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new Microsoft.Win32.OpenFileDialog { Title = "Pick Center Logo", Filter = "Images|*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.svg" };
        if (dlg.ShowDialog() == true) SetLogoPath(dlg.FileName);
    }

    private void ClearLogo_Click(object sender, RoutedEventArgs e)
    {
        _logoPath = "";
        LogoPathLabel.Text = "No logo (or drop an image)";
        SchedulePreview();
    }

    private void PickOutputDir_Click(object sender, RoutedEventArgs e)
    {
        using var dlg = new System.Windows.Forms.FolderBrowserDialog { Description = "Default Kyuer export folder" };
        if (dlg.ShowDialog() == System.Windows.Forms.DialogResult.OK && !string.IsNullOrWhiteSpace(dlg.SelectedPath))
        {
            _config.KyuerCustomOutputDir = dlg.SelectedPath;
            _configService.Save(_config);
            SyncOutputDirLabel();
        }
    }

    private async void BatchCsv_Click(object sender, RoutedEventArgs e) => await PromptAndRunBatchAsync();

    private async Task PromptAndRunBatchAsync()
    {
        var dlg = new Microsoft.Win32.OpenFileDialog { Title = "Select CSV for Bulk QR Generation", Filter = "CSV Files|*.csv|All files|*.*" };
        if (dlg.ShowDialog() == true)
            await RunBatchCsvAsync(dlg.FileName);
    }

    private async void RefreshPreview_Click(object sender, RoutedEventArgs e) => await RenderPreviewAsync();

    private async void Export_Click(object sender, RoutedEventArgs e)
    {
        var fmt = TagOf(ExportFormatCombo, "png");
        var filter = fmt switch
        {
            "svg" => "SVG Vector (*.svg)|*.svg",
            "pdf" => "PDF Document (*.pdf)|*.pdf",
            "webp" => "WebP Image (*.webp)|*.webp",
            "jpg" => "JPEG Image (*.jpg)|*.jpg",
            _ => "PNG Image (*.png)|*.png"
        };
        var ptype = TagOf(PayloadTypeCombo, "url");
        var dlg = new Microsoft.Win32.SaveFileDialog
        {
            Title = "Export Custom QR Code",
            Filter = filter,
            FileName = $"kyuer_{ptype}.{fmt}",
            InitialDirectory = Directory.Exists(_config.KyuerCustomOutputDir) ? _config.KyuerCustomOutputDir : Environment.GetFolderPath(Environment.SpecialFolder.MyPictures)
        };
        if (dlg.ShowDialog() != true) return;

        var opts = BuildOptionsJson(fmt);
        _setStatus($"Kyuer: exporting {Path.GetFileName(dlg.FileName)}…");
        try
        {
            using var doc = await _bridge.RunSingleAsync(["--cmd", "kyuer-export", "--out-path", dlg.FileName, "--options", opts]);
            if (doc is null) return;
            var r = doc.RootElement;
            if (r.TryGetProperty("event", out var ep) && ep.GetString() == "done")
            {
                _lastExportPath = r.GetProperty("output_path").GetString() ?? dlg.FileName;
                OpenLastBtn.IsEnabled = true;
                RevealLastBtn.IsEnabled = true;
                FileProcessed?.Invoke(_lastExportPath, "Kyuer");
                var scan = r.TryGetProperty("scan_status", out var sp) ? sp.GetString() : "";
                _setStatus($"Exported {Path.GetFileName(_lastExportPath)} ({scan}).");
            }
            else
            {
                var err = r.TryGetProperty("error", out var errp) ? errp.GetString() : "Export failed.";
                _setStatus($"Kyuer export error: {err}");
            }
        }
        catch (Exception ex) { _setStatus($"Kyuer export error: {ex.Message}"); }
    }

    private async void CopyPng_Click(object sender, RoutedEventArgs e)
    {
        try
        {
            var tmp = Path.Combine(_configService.AppDataDir, "kyuer_clipboard.png");
            var opts = BuildOptionsJson("png");
            using var doc = await _bridge.RunSingleAsync(["--cmd", "kyuer-export", "--out-path", tmp, "--options", opts]);
            if (doc is null || !File.Exists(tmp)) return;

            var bmp = new BitmapImage();
            bmp.BeginInit();
            bmp.CacheOption = BitmapCacheOption.OnLoad;
            bmp.UriSource = new Uri(tmp);
            bmp.EndInit();
            bmp.Freeze();

            var data = new System.Windows.DataObject();
            data.SetImage(bmp);
            var bytes = File.ReadAllBytes(tmp);
            data.SetData("PNG", new MemoryStream(bytes));
            System.Windows.Clipboard.SetDataObject(data, true);
            _setStatus("Copied custom QR PNG to clipboard.");
        }
        catch (Exception ex) { _setStatus($"Copy failed: {ex.Message}"); }
    }

    private async void SendToEdit_Click(object sender, RoutedEventArgs e)
    {
        if (sender is not System.Windows.Controls.Button b || b.Tag is not string target) return;
        try
        {
            var outPng = Path.Combine(_configService.AppDataDir, $"kyuer_handoff_{DateTime.Now:yyyyMMdd_HHmmss}.png");
            var opts = BuildOptionsJson("png");
            using var doc = await _bridge.RunSingleAsync(["--cmd", "kyuer-export", "--out-path", outPng, "--options", opts]);
            if (doc is not null && File.Exists(outPng))
                SendToEditRequested?.Invoke(outPng, target);
        }
        catch (Exception ex) { _setStatus($"Handoff failed: {ex.Message}"); }
    }

    private void OpenLast_Click(object sender, RoutedEventArgs e)
    {
        if (!string.IsNullOrEmpty(_lastExportPath) && (File.Exists(_lastExportPath) || Directory.Exists(_lastExportPath)))
            Process.Start(new ProcessStartInfo(_lastExportPath) { UseShellExecute = true });
    }

    private void RevealLast_Click(object sender, RoutedEventArgs e)
    {
        if (string.IsNullOrEmpty(_lastExportPath)) return;
        if (Directory.Exists(_lastExportPath)) Process.Start("explorer.exe", _lastExportPath);
        else if (File.Exists(_lastExportPath)) Process.Start("explorer.exe", $"/select,\"{_lastExportPath}\"");
    }

    private void Panel_DragOver(object sender, System.Windows.DragEventArgs e)
    {
        e.Effects = (e.Data.GetDataPresent(System.Windows.DataFormats.FileDrop) || e.Data.GetDataPresent(System.Windows.DataFormats.UnicodeText))
            ? System.Windows.DragDropEffects.Copy
            : System.Windows.DragDropEffects.None;
        e.Handled = true;
    }

    private async void Panel_Drop(object sender, System.Windows.DragEventArgs e)
    {
        if (e.Data.GetData(System.Windows.DataFormats.FileDrop) is string[] files && files.Length > 0)
        {
            var first = files[0];
            var ext = Path.GetExtension(first).ToLowerInvariant();
            if (ext == ".csv") await RunBatchCsvAsync(first);
            else if (ext is ".png" or ".jpg" or ".jpeg" or ".webp" or ".bmp" or ".svg") SetLogoPath(first);
        }
        else if (e.Data.GetData(System.Windows.DataFormats.UnicodeText) is string txt && !string.IsNullOrWhiteSpace(txt))
        {
            LoadUrlOrText(txt);
        }
    }
}
