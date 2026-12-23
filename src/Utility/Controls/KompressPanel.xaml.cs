using System.Collections.ObjectModel;
using System.Diagnostics;
using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using Utility.Models;
using Utility.Services;

namespace Utility.Controls;

public partial class KompressPanel : System.Windows.Controls.UserControl
{
    private readonly UtilityConfigService _configService;
    private readonly UtilityConfig _config;
    private readonly PythonBridge _bridge;
    private readonly Action<string> _setStatus;
    private readonly ObservableCollection<KompressItem> _items = [];
    private bool _loadingConfig = true;

    public event Action<string, string>? FileProcessed;

    public KompressPanel(UtilityConfigService configService, UtilityConfig config, PythonBridge bridge, Action<string> setStatus)
    {
        _configService = configService;
        _config = config;
        _bridge = bridge;
        _setStatus = setStatus;
        InitializeComponent();

        _loadingConfig = true;
        SelectByTag(PresetCombo, config.KompressPreset);
        SelectByTag(OutputModeCombo, config.KompressOutputMode);
        SelectByTag(MaxDimCombo, config.KompressMaxDim.ToString());
        TargetValueBox.Text = config.KompressTargetMb > 0 ? config.KompressTargetMb.ToString("0.##") : "8";
        StripMetaCheck.IsChecked = config.KompressStripMetadata;
        SyncTargetVisibility();
        _loadingConfig = false;

        QueueListBox.ItemsSource = _items;
        _items.CollectionChanged += (_, _) => UpdateState();
        SyncOutputDirLabel();
        UpdateState();
    }

    public void ApplyPreset(string? preset)
    {
        if (string.IsNullOrWhiteSpace(preset)) return;
        switch (preset.ToLowerInvariant())
        {
            case "light":
            case "balanced":
            case "strong":
            case "target":
                SelectByTag(PresetCombo, preset.ToLowerInvariant());
                SyncTargetVisibility();
                break;
            case "pack":
                SelectByTag(OutputModeCombo, "zip");
                break;
            case "media":
                SelectByTag(PresetCombo, "balanced");
                SelectByTag(MaxDimCombo, "720");
                break;
            case "docs":
                SelectByTag(PresetCombo, "balanced");
                SelectByTag(OutputModeCombo, "original");
                break;
        }
    }

    public void SyncOutputDirLabel()
    {
        if (_config.KompressSaveBesideSource || string.IsNullOrWhiteSpace(_config.KompressCustomOutputDir))
            OutputDirLabel.Text = "Beside source";
        else
            OutputDirLabel.Text = Path.GetFileName(_config.KompressCustomOutputDir.TrimEnd('\\', '/'));
    }

    public void AddFiles(IEnumerable<string> paths)
    {
        foreach (var raw in paths)
        {
            if (Directory.Exists(raw))
            {
                AddFolderRecursive(raw);
                continue;
            }
            if (!File.Exists(raw)) continue;
            AddSingleFile(raw, "", "", "");
        }
        UpdateState();
        if (QueueListBox.SelectedItem is null && _items.Count > 0) QueueListBox.SelectedIndex = 0;
    }

    private void AddFolderRecursive(string folderPath)
    {
        var root = new DirectoryInfo(folderPath);
        if (!root.Exists) return;
        var rootParent = root.Parent?.FullName ?? root.FullName;
        foreach (var file in root.EnumerateFiles("*", SearchOption.AllDirectories))
        {
            var relDir = Path.GetDirectoryName(Path.GetRelativePath(root.FullName, file.FullName)) ?? "";
            AddSingleFile(file.FullName, relDir, root.Name, rootParent);
        }
    }

    private void AddSingleFile(string path, string relSubDir, string rootName, string rootParent)
    {
        if (_items.Any(i => string.Equals(i.FilePath, path, StringComparison.OrdinalIgnoreCase))) return;
        var fi = new FileInfo(path);
        _items.Add(new KompressItem
        {
            FilePath = fi.FullName,
            FileName = string.IsNullOrEmpty(relSubDir) ? fi.Name : $"{relSubDir}\\{fi.Name}",
            Category = DetectCategoryLabel(fi.Extension),
            RelativeSubDir = relSubDir,
            SourceRootName = rootName,
            SourceRootParent = rootParent,
            OriginalBytes = fi.Length,
            OriginalSizeText = FormatBytes(fi.Length),
            MethodText = "Ready"
        });
    }

    public void CancelAll() { foreach (var i in _items) i.CancelSource?.Cancel(); }

    private static string DetectCategoryLabel(string ext)
    {
        var e = ext.ToLowerInvariant();
        if (e is ".jpg" or ".jpeg" or ".png" or ".webp" or ".bmp" or ".tiff" or ".tif" or ".heic" or ".heif" or ".avif" or ".gif") return "IMAGE";
        if (e is ".mp4" or ".mkv" or ".mov" or ".avi" or ".webm" or ".flv" or ".wmv" or ".m4v" or ".ts" or ".mpg" or ".mpeg" or ".3gp") return "VIDEO";
        if (e is ".mp3" or ".wav" or ".flac" or ".m4a" or ".aac" or ".ogg" or ".opus" or ".wma" or ".aiff" or ".aif") return "AUDIO";
        if (e is ".pdf") return "PDF";
        if (e is ".docx" or ".pptx" or ".xlsx") return "OFFICE";
        if (e is ".json" or ".xml" or ".svg" or ".html" or ".htm" or ".css" or ".js" or ".csv" or ".txt" or ".md" or ".log") return "TEXT";
        if (e is ".zip" or ".tar" or ".gz" or ".tgz" or ".bz2" or ".xz") return "ARCHIVE";
        return "FILE";
    }

    private static void SelectByTag(System.Windows.Controls.ComboBox cb, string tag)
    {
        for (int i = 0; i < cb.Items.Count; i++)
            if (cb.Items[i] is ComboBoxItem ci && string.Equals(ci.Tag?.ToString(), tag, StringComparison.OrdinalIgnoreCase))
            { cb.SelectedIndex = i; return; }
    }

    private static string TagOf(System.Windows.Controls.ComboBox cb, string fallback) => (cb.SelectedItem as ComboBoxItem)?.Tag?.ToString() ?? fallback;

    private static string FormatBytes(long bytes)
    {
        var abs = Math.Abs(bytes);
        if (abs < 1024) return $"{bytes} B";
        string[] u = ["KB", "MB", "GB", "TB"];
        double v = abs / 1024.0;
        int i = 0;
        while (v >= 1024 && i < u.Length - 1) { v /= 1024; i++; }
        var sign = bytes < 0 ? "-" : "";
        return $"{sign}{(v >= 10 ? v.ToString("0.0") : v.ToString("0.00"))} {u[i]}";
    }

    private void SyncTargetVisibility()
    {
        if (PresetCombo is null || TargetSizePanel is null) return;
        TargetSizePanel.Visibility = TagOf(PresetCombo, "balanced") == "target" ? Visibility.Visible : Visibility.Collapsed;
    }

    private long ComputeTargetBytes()
    {
        if (!double.TryParse(TargetValueBox?.Text?.Trim(), System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out var val) || val <= 0)
            val = 8;
        var unit = TagOf(TargetUnitCombo, "mb");
        return unit == "kb" ? (long)Math.Round(val * 1024.0) : (long)Math.Round(val * 1024.0 * 1024.0);
    }

    private void UpdateState()
    {
        if (EmptyState is null || QueueListBox is null || CompressAllButton is null || PackZipButton is null || CountText is null || TotalSavingsText is null) return;
        var has = _items.Count > 0;
        EmptyState.Visibility = has ? Visibility.Collapsed : Visibility.Visible;
        QueueListBox.Visibility = has ? Visibility.Visible : Visibility.Collapsed;
        CompressAllButton.IsEnabled = _items.Any(i => !i.IsRunning && !i.IsDone);
        PackZipButton.IsEnabled = _items.Count >= 1;
        CountText.Text = _items.Count == 1 ? "1 file" : $"{_items.Count} files";

        var done = _items.Where(i => i.IsDone && i.OriginalBytes > 0).ToList();
        if (done.Count == 0)
        {
            var totalOrig = _items.Sum(i => i.OriginalBytes);
            TotalSavingsText.Text = totalOrig > 0 ? $"Queued: {FormatBytes(totalOrig)}" : "No files queued";
        }
        else
        {
            var origSum = done.Sum(i => i.OriginalBytes);
            var outSum = done.Sum(i => i.OutputBytes);
            var saved = origSum - outSum;
            var pct = origSum > 0 ? saved / (double)origSum * 100.0 : 0.0;
            TotalSavingsText.Text = $"{FormatBytes(origSum)} → {FormatBytes(outSum)} ({(saved >= 0 ? "-" : "+")}{Math.Abs(pct):0.0}%)";
        }
    }

    private void SaveOptions()
    {
        if (_loadingConfig || _config is null || _configService is null || PresetCombo is null || OutputModeCombo is null || MaxDimCombo is null || StripMetaCheck is null || TargetUnitCombo is null || TargetValueBox is null) return;
        _config.KompressPreset = TagOf(PresetCombo, "balanced");
        _config.KompressOutputMode = TagOf(OutputModeCombo, "original");
        _config.KompressMaxDim = int.TryParse(TagOf(MaxDimCombo, "0"), out var md) ? md : 0;
        _config.KompressStripMetadata = StripMetaCheck.IsChecked == true;
        if (double.TryParse(TargetValueBox.Text.Trim(), System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out var tv) && tv > 0)
            _config.KompressTargetMb = TagOf(TargetUnitCombo, "mb") == "kb" ? tv / 1024.0 : tv;
        _configService.Save(_config);
    }

    private string ResolveOutDir(KompressItem item)
    {
        if (!string.IsNullOrEmpty(item.SourceRootName))
        {
            var baseDir = (!_config.KompressSaveBesideSource && !string.IsNullOrWhiteSpace(_config.KompressCustomOutputDir))
                ? Path.Combine(_config.KompressCustomOutputDir, item.SourceRootName + "_compressed")
                : Path.Combine(item.SourceRootParent, item.SourceRootName + "_compressed");
            var finalDir = string.IsNullOrEmpty(item.RelativeSubDir) ? baseDir : Path.Combine(baseDir, item.RelativeSubDir);
            Directory.CreateDirectory(finalDir);
            return finalDir;
        }
        if (!_config.KompressSaveBesideSource && !string.IsNullOrWhiteSpace(_config.KompressCustomOutputDir))
        {
            Directory.CreateDirectory(_config.KompressCustomOutputDir);
            return _config.KompressCustomOutputDir;
        }
        return Path.GetDirectoryName(item.FilePath) ?? Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
    }

    private async Task ProcessItemAsync(KompressItem item)
    {
        if (item.IsRunning) return;
        item.CancelSource?.Dispose();
        item.CancelSource = new CancellationTokenSource();
        item.IsRunning = true; item.IsDone = false; item.HasError = false; item.ErrorMessage = "";
        item.Progress = 3; item.StageText = "Starting…";
        item.SavingsText = "";
        UpdateState();

        var optsJson = JsonSerializer.Serialize(new
        {
            preset = TagOf(PresetCombo, "balanced"),
            target_bytes = ComputeTargetBytes(),
            output_mode = TagOf(OutputModeCombo, "original"),
            max_dim = int.TryParse(TagOf(MaxDimCombo, "0"), out var md) ? md : 0,
            strip_metadata = StripMetaCheck.IsChecked == true,
            keep_smaller_only = KeepSmallerCheck.IsChecked == true
        });

        try
        {
            await _bridge.StreamAsync(
                ["--cmd", "kompress-run", "--src", item.FilePath, "--out-dir", ResolveOutDir(item), "--options", optsJson],
                doc =>
                {
                    using (doc)
                    {
                        var r = doc.RootElement;
                        var ev = r.GetProperty("event").GetString();
                        Dispatcher.Invoke(() =>
                        {
                            if (ev == "progress")
                            {
                                item.Progress = r.GetProperty("progress").GetDouble();
                                item.StageText = $"{Math.Round(item.Progress)}% · {r.GetProperty("stage").GetString()}";
                            }
                            else if (ev == "done")
                            {
                                item.Progress = 100;
                                item.OutputPath = r.GetProperty("output_path").GetString() ?? "";
                                var fname = r.GetProperty("output_filename").GetString() ?? "";
                                var outSize = r.GetProperty("output_size").GetInt64();
                                var savedBytes = r.GetProperty("saved_bytes").GetInt64();
                                var savedPct = r.GetProperty("saved_pct").GetDouble();
                                var keptOrig = r.TryGetProperty("kept_original", out var ko) && ko.GetBoolean();
                                item.OutputBytes = outSize;
                                item.ResultSizeText = $" → {FormatBytes(outSize)}";
                                item.MethodText = r.GetProperty("method").GetString() ?? "Done";
                                item.SavingsText = keptOrig
                                    ? "Kept orig"
                                    : savedBytes >= 0 ? $"-{savedPct:0.0}% (saved {FormatBytes(savedBytes)})" : $"+{Math.Abs(savedPct):0.0}%";
                                item.IsDone = true; item.StageText = "Done";
                                _setStatus($"Kompress: saved {fname} ({item.SavingsText})");
                                FileProcessed?.Invoke(item.OutputPath, "Kompress");
                                if (QueueListBox.SelectedItem == item) RefreshComparePreview();
                            }
                            else if (ev == "error") { item.HasError = true; item.ErrorMessage = r.GetProperty("error").GetString() ?? "Compression failed."; }
                        });
                    }
                }, item.CancelSource.Token);
        }
        catch (OperationCanceledException) { item.StageText = "Cancelled"; }
        catch (Exception ex) { item.HasError = true; item.ErrorMessage = ex.Message; }
        finally { item.IsRunning = false; UpdateState(); }
    }

    private void RefreshComparePreview()
    {
        if (CompareHost is null || CompareBeforeImage is null || CompareAfterImage is null || ComparePlaceholder is null || CompareSliderBar is null || CompareMetaText is null || SplitDividerLine is null) return;
        if (QueueListBox.SelectedItem is not KompressItem item || item.Category != "IMAGE" || !File.Exists(item.FilePath))
        {
            CompareBeforeImage.Visibility = Visibility.Collapsed;
            CompareAfterImage.Visibility = Visibility.Collapsed;
            SplitDividerLine.Visibility = Visibility.Collapsed;
            CompareSliderBar.Visibility = Visibility.Collapsed;
            ComparePlaceholder.Visibility = Visibility.Visible;
            CompareMetaText.Text = "Before / After Compare";
            ComparePlaceholder.Text = QueueListBox.SelectedItem is KompressItem nonImg
                ? $"{nonImg.FileName}\n{nonImg.OriginalSizeText}{nonImg.ResultSizeText}\n{nonImg.MethodText}"
                : "Select a compressed image to compare Before / After";
            return;
        }

        LoadBmp(CompareBeforeImage, item.FilePath);
        CompareBeforeImage.Visibility = Visibility.Visible;
        ComparePlaceholder.Visibility = Visibility.Collapsed;

        if (item.IsDone && File.Exists(item.OutputPath))
        {
            LoadBmp(CompareAfterImage, item.OutputPath);
            CompareAfterImage.Visibility = Visibility.Visible;
            CompareSliderBar.Visibility = Visibility.Visible;
            SplitDividerLine.Visibility = Visibility.Visible;
            CompareMetaText.Text = $"{item.OriginalSizeText}  |  {FormatBytes(item.OutputBytes)} ({item.SavingsText})";
            ApplySplitClip();
        }
        else
        {
            CompareAfterImage.Visibility = Visibility.Collapsed;
            CompareBeforeImage.Clip = null;
            CompareSliderBar.Visibility = Visibility.Collapsed;
            SplitDividerLine.Visibility = Visibility.Collapsed;
            CompareMetaText.Text = $"Original: {item.OriginalSizeText}";
        }
    }

    private static void LoadBmp(System.Windows.Controls.Image target, string path)
    {
        try
        {
            var bmp = new BitmapImage();
            bmp.BeginInit();
            bmp.CacheOption = BitmapCacheOption.OnLoad;
            bmp.UriSource = new Uri(path);
            bmp.EndInit();
            bmp.Freeze();
            target.Source = bmp;
        }
        catch { }
    }

    private void ApplySplitClip()
    {
        if (CompareHost is null || CompareBeforeImage is null || SplitDividerLine is null || SplitSlider is null) return;
        if (CompareAfterImage.Visibility != Visibility.Visible || CompareHost.ActualWidth <= 2 || CompareHost.ActualHeight <= 2)
        {
            CompareBeforeImage.Clip = null;
            return;
        }
        double splitX = CompareHost.ActualWidth * (SplitSlider.Value / 100.0);
        CompareBeforeImage.Clip = new RectangleGeometry(new Rect(0, 0, splitX, CompareHost.ActualHeight));
        Canvas.SetLeft(SplitDividerLine, Math.Max(0, splitX - 1));
        SplitDividerLine.Height = CompareHost.ActualHeight;
    }

    private void SplitSlider_Changed(object sender, RoutedPropertyChangedEventArgs<double> e) => ApplySplitClip();
    private void CompareHost_SizeChanged(object sender, SizeChangedEventArgs e) => ApplySplitClip();
    private void Queue_SelectionChanged(object sender, SelectionChangedEventArgs e) => RefreshComparePreview();

    private void Options_Changed(object sender, RoutedEventArgs e)
    {
        if (_loadingConfig) return;
        SyncTargetVisibility();
        SaveOptions();
    }

    private void Target_Changed(object sender, TextChangedEventArgs e)
    {
        if (_loadingConfig) return;
        SaveOptions();
    }

    private void UploadPreset_Click(object sender, RoutedEventArgs e)
    {
        if (sender is not FrameworkElement { Tag: string tag }) return;
        var parts = tag.Split(':', 2);
        if (parts.Length != 2) return;
        _loadingConfig = true;
        SelectByTag(PresetCombo, "target");
        SelectByTag(TargetUnitCombo, parts[1]);
        TargetValueBox.Text = parts[0];
        SyncTargetVisibility();
        _loadingConfig = false;
        SaveOptions();
        _setStatus($"Kompress target set: {parts[0]} {parts[1].ToUpperInvariant()}");
    }

    private void AddFiles_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new Microsoft.Win32.OpenFileDialog { Multiselect = true, Title = "Select any files to compress" };
        if (dlg.ShowDialog() == true) AddFiles(dlg.FileNames);
    }

    private void AddFolder_Click(object sender, RoutedEventArgs e)
    {
        using var dlg = new System.Windows.Forms.FolderBrowserDialog { Description = "Select folder to compress recursively" };
        if (dlg.ShowDialog() == System.Windows.Forms.DialogResult.OK && !string.IsNullOrWhiteSpace(dlg.SelectedPath))
        {
            AddFiles([dlg.SelectedPath]);
            _setStatus($"Kompress: queued folder {Path.GetFileName(dlg.SelectedPath)} ({_items.Count} files total)");
        }
    }

    private void Panel_DragOver(object sender, System.Windows.DragEventArgs e)
    { e.Effects = e.Data.GetDataPresent(System.Windows.DataFormats.FileDrop) ? System.Windows.DragDropEffects.Copy : System.Windows.DragDropEffects.None; e.Handled = true; }

    private void Panel_Drop(object sender, System.Windows.DragEventArgs e)
    { if (e.Data.GetData(System.Windows.DataFormats.FileDrop) is string[] files) AddFiles(files); }

    private void OutputDir_Click(object sender, RoutedEventArgs e)
    {
        using var dlg = new System.Windows.Forms.FolderBrowserDialog { Description = "Select Kompress output folder (Cancel to save beside source)" };
        if (dlg.ShowDialog() == System.Windows.Forms.DialogResult.OK && !string.IsNullOrWhiteSpace(dlg.SelectedPath))
        { _config.KompressSaveBesideSource = false; _config.KompressCustomOutputDir = dlg.SelectedPath; }
        else _config.KompressSaveBesideSource = true;
        _configService.Save(_config);
        SyncOutputDirLabel();
    }

    private async void CompressAll_Click(object sender, RoutedEventArgs e)
    {
        var pending = _items.Where(i => !i.IsRunning && !i.IsDone).ToList();
        _setStatus($"Kompress: compressing {pending.Count} file(s)…");
        foreach (var item in pending) await ProcessItemAsync(item);
    }

    private async void PackZip_Click(object sender, RoutedEventArgs e)
    {
        if (_items.Count == 0) return;
        var dlg = new Microsoft.Win32.SaveFileDialog
        {
            Title = "Pack files into compressed archive",
            Filter = "ZIP Archive (*.zip)|*.zip|TAR.XZ Max (*.tar.xz)|*.tar.xz",
            FileName = _items.Count == 1 ? Path.GetFileNameWithoutExtension(_items[0].FileName) + ".zip" : "compressed_bundle.zip",
            InitialDirectory = ResolveOutDir(_items[0])
        };
        if (dlg.ShowDialog() != true) return;
        var fmt = dlg.FileName.EndsWith(".tar.xz", StringComparison.OrdinalIgnoreCase) ? "tar.xz" : "zip";
        PackZipButton.IsEnabled = false;
        try
        {
            string? err = null;
            string? savedPath = null;
            await _bridge.StreamAsync(
                ["--cmd", "kompress-pack", "--files-json", JsonSerializer.Serialize(_items.Select(i => i.FilePath).ToList()), "--out-path", dlg.FileName, "--options", JsonSerializer.Serialize(new { format = fmt })],
                doc =>
                {
                    using (doc)
                    {
                        var r = doc.RootElement;
                        var ev = r.GetProperty("event").GetString();
                        Dispatcher.Invoke(() =>
                        {
                            if (ev == "progress") _setStatus($"Kompress pack: {Math.Round(r.GetProperty("progress").GetDouble())}% · {r.GetProperty("stage").GetString()}");
                            else if (ev == "done")
                            {
                                savedPath = r.GetProperty("output_path").GetString();
                                var orig = r.GetProperty("original_size").GetInt64();
                                var outSz = r.GetProperty("output_size").GetInt64();
                                var pct = r.GetProperty("saved_pct").GetDouble();
                                _setStatus($"Packed archive saved: {Path.GetFileName(savedPath)} ({FormatBytes(orig)} → {FormatBytes(outSz)}, -{pct:0.0}%)");
                                if (!string.IsNullOrEmpty(savedPath)) FileProcessed?.Invoke(savedPath, "Kompress");
                                Process.Start("explorer.exe", $"/select,\"{savedPath}\"");
                            }
                            else if (ev == "error") err = r.GetProperty("error").GetString();
                        });
                    }
                });
            if (err is not null) System.Windows.MessageBox.Show(err, "Pack Failed", MessageBoxButton.OK, MessageBoxImage.Warning);
        }
        finally { PackZipButton.IsEnabled = _items.Count >= 1; }
    }

    private async void CompressSingle_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: KompressItem i }) await ProcessItemAsync(i); }
    private void CancelSingle_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: KompressItem i }) i.CancelSource?.Cancel(); }
    private void OpenOutput_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: KompressItem i } && File.Exists(i.OutputPath)) Process.Start(new ProcessStartInfo(i.OutputPath) { UseShellExecute = true }); }
    private void RevealOutput_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: KompressItem i } && File.Exists(i.OutputPath)) Process.Start("explorer.exe", $"/select,\"{i.OutputPath}\""); }
    private void DeleteItem_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: KompressItem i }) { i.CancelSource?.Cancel(); _items.Remove(i); RefreshComparePreview(); } }
    private void ClearAll_Click(object sender, RoutedEventArgs e) { CancelAll(); _items.Clear(); RefreshComparePreview(); }
}
