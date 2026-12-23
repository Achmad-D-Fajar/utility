using System.Collections.ObjectModel;
using System.Diagnostics;
using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using Utility.Models;
using Utility.Services;

namespace Utility.Controls;

public partial class KonvertPanel : System.Windows.Controls.UserControl
{
    private readonly UtilityConfigService _configService;
    private readonly UtilityConfig _config;
    private readonly PythonBridge _bridge;
    private readonly Action<string> _setStatus;
    private readonly ObservableCollection<KonvertItem> _items = [];
    private string _activePreset = "all";
    private bool _suppressSetAll;
    private FileSystemWatcher? _watcher;
    private readonly HashSet<string> _watchInFlight = new(StringComparer.OrdinalIgnoreCase);
    private static readonly string[] CompoundExts = [".tar.gz", ".tar.bz2", ".tar.xz"];
    private static readonly HashSet<string> ImageExts = new(StringComparer.OrdinalIgnoreCase) { ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif", ".heic", ".heif", ".avif", ".gif" };

    public event Action<string, string>? FileProcessed;

    public KonvertPanel(UtilityConfigService configService, UtilityConfig config, PythonBridge bridge, Action<string> setStatus)
    {
        _configService = configService;
        _config = config;
        _bridge = bridge;
        _setStatus = setStatus;
        InitializeComponent();

        QueueListBox.ItemsSource = _items;
        _items.CollectionChanged += (_, _) => UpdateState();
        SyncOutputDirLabel();
        PopulateSetAll();
        InitWatchUi();
        UpdateState();
    }

    public void SyncOutputDirLabel()
    {
        if (_config.KonvertSaveBesideSource || string.IsNullOrWhiteSpace(_config.KonvertCustomOutputDir))
            OutputDirLabel.Text = "Save: Beside source";
        else
            OutputDirLabel.Text = $"Save: {Path.GetFileName(_config.KonvertCustomOutputDir.TrimEnd('\\', '/'))}";
    }

    public void ApplyPreset(string? preset)
    {
        if (string.IsNullOrWhiteSpace(preset)) return;
        _activePreset = preset;
        var chip = preset switch
        {
            "doc-pdf" => ChipDocPdf,
            "img-pdf" => ChipImgPdf,
            "img-img" => ChipImgImg,
            "vid-vid" => ChipVidVid,
            "aud-aud" => ChipAudAud,
            "vid-aud" => ChipVidAud,
            "data-arc" => ChipDataArc,
            _ => ChipAll
        };
        chip.IsChecked = true;
    }

    public async Task AddFilesAsync(IEnumerable<string> paths)
    {
        foreach (var raw in paths)
        {
            if (!File.Exists(raw)) continue;
            if (_items.Any(i => string.Equals(i.FilePath, raw, StringComparison.OrdinalIgnoreCase))) continue;
            var fi = new FileInfo(raw);
            var item = new KonvertItem
            {
                FilePath = fi.FullName,
                FileName = fi.Name,
                SrcExt = ExtractExt(raw),
                SizeBytes = fi.Length,
                SizeText = FormatBytes(fi.Length)
            };
            _items.Add(item);
            await LoadTargetsAsync(item);
        }
        UpdateState();
    }

    public void CancelAll()
    {
        foreach (var item in _items) item.CancelSource?.Cancel();
        StopWatcher();
    }

    private void UpdateState()
    {
        var has = _items.Count > 0;
        EmptyState.Visibility = has ? Visibility.Collapsed : Visibility.Visible;
        QueueListBox.Visibility = has ? Visibility.Visible : Visibility.Collapsed;
        MergePdfButton.IsEnabled = _items.Count >= 2;
        if (ContactSheetButton is not null) ContactSheetButton.IsEnabled = _items.Count(i => ImageExts.Contains(Path.GetExtension(i.FilePath))) >= 1;
        ConvertAllButton.IsEnabled = _items.Any(i => !i.IsRunning && !i.IsDone);
    }

    private void PopulateSetAll()
    {
        _suppressSetAll = true;
        SetAllCombo.Items.Clear();
        SetAllCombo.Items.Add("—");
        foreach (var ext in new[] { "pdf", "docx", "png", "jpg", "webp", "bmp", "tiff", "ico", "mp4", "mkv", "webm", "mov", "avi", "gif", "mp3", "wav", "flac", "m4a", "ogg", "opus", "xlsx", "csv", "json", "yaml", "zip", "tar.gz", "7z" })
            SetAllCombo.Items.Add(ext.ToUpperInvariant());
        SetAllCombo.SelectedIndex = 0;
        _suppressSetAll = false;
    }

    private static string ExtractExt(string path)
    {
        var low = Path.GetFileName(path).ToLowerInvariant();
        foreach (var c in CompoundExts) if (low.EndsWith(c)) return c.TrimStart('.');
        if (low.EndsWith(".tgz")) return "tar.gz";
        return Path.GetExtension(low).TrimStart('.');
    }

    private static string FormatBytes(long bytes)
    {
        if (bytes < 1024) return $"{bytes} B";
        string[] units = ["KB", "MB", "GB", "TB"];
        double val = bytes / 1024.0;
        int i = 0;
        while (val >= 1024 && i < units.Length - 1) { val /= 1024; i++; }
        return $"{(val >= 10 ? val.ToString("0.0") : val.ToString("0.00"))} {units[i]}";
    }

    private async Task LoadTargetsAsync(KonvertItem item)
    {
        try
        {
            var doc = await _bridge.RunSingleAsync(["--cmd", "konvert-targets", "--ext", item.SrcExt]);
            if (doc is null) return;
            using (doc)
            {
                var data = doc.RootElement.GetProperty("data");
                var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                item.AvailableTargets.Clear();
                if (data.TryGetProperty("priority", out var prio))
                    AddTargetArray(item, prio, seen);
                if (data.TryGetProperty("groups", out var groups))
                    foreach (var g in groups.EnumerateObject())
                        AddTargetArray(item, g.Value, seen);
                item.TargetExt = PickDefaultTarget(item);
            }
        }
        catch (Exception ex) { item.HasError = true; item.ErrorMessage = ex.Message; }
    }

    private static void AddTargetArray(KonvertItem item, JsonElement arr, HashSet<string> seen)
    {
        foreach (var el in arr.EnumerateArray())
        {
            var ext = el.GetProperty("ext").GetString() ?? "";
            if (string.IsNullOrEmpty(ext) || !seen.Add(ext)) continue;
            item.AvailableTargets.Add(new TargetOption
            {
                Ext = ext,
                Label = el.GetProperty("label").GetString() ?? ext.ToUpperInvariant(),
                Route = el.GetProperty("route").GetString() ?? "",
                Hops = el.GetProperty("hops").GetInt32()
            });
        }
    }

    private string PickDefaultTarget(KonvertItem item)
    {
        var exts = item.AvailableTargets.Select(t => t.Ext).ToHashSet(StringComparer.OrdinalIgnoreCase);
        var p = _activePreset switch
        {
            "doc-pdf" => "pdf",
            "img-pdf" => "pdf",
            "img-img" => item.SrcExt == "png" ? "jpg" : "png",
            "vid-vid" => item.SrcExt == "mp4" ? "mkv" : "mp4",
            "aud-aud" => item.SrcExt == "mp3" ? "wav" : "mp3",
            "vid-aud" => "mp3",
            _ => ""
        };
        if (!string.IsNullOrEmpty(p) && exts.Contains(p)) return p;
        if (item.SrcExt == "pdf" && exts.Contains("docx")) return "docx";
        if (exts.Contains("pdf") && item.SrcExt != "pdf") return "pdf";
        if (exts.Contains("mp3") && item.SrcExt is "mp4" or "mkv" or "mov" or "avi" or "webm") return "mp3";
        return item.AvailableTargets.FirstOrDefault()?.Ext ?? "";
    }

    private string ResolveOutDir(string srcPath)
    {
        if (!_config.KonvertSaveBesideSource && !string.IsNullOrWhiteSpace(_config.KonvertCustomOutputDir))
        {
            Directory.CreateDirectory(_config.KonvertCustomOutputDir);
            return _config.KonvertCustomOutputDir;
        }
        return Path.GetDirectoryName(srcPath) ?? Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
    }

    private async Task ConvertItemAsync(KonvertItem item)
    {
        if (item.IsRunning || string.IsNullOrWhiteSpace(item.TargetExt)) return;
        item.CancelSource?.Dispose();
        item.CancelSource = new CancellationTokenSource();
        item.IsRunning = true; item.IsDone = false; item.HasError = false; item.ErrorMessage = "";
        item.Progress = 2; item.StageText = "Starting…";
        UpdateState();

        var opts = new Dictionary<string, object>();
        if (item.TargetExt == "pdf" && new[] { "png", "jpg", "webp", "bmp", "tiff", "gif", "heic", "avif" }.Contains(item.SrcExt))
            opts["page_size"] = item.QualityOption;
        else if (new[] { "mp3", "m4a", "aac", "ogg", "opus", "wma", "ac3" }.Contains(item.TargetExt))
            opts["audio_bitrate"] = item.QualityOption;
        else
            opts["quality"] = item.QualityOption;

        try
        {
            await _bridge.StreamAsync(
                ["--cmd", "konvert-run", "--src", item.FilePath, "--dst-ext", item.TargetExt, "--out-dir", ResolveOutDir(item.FilePath), "--options", JsonSerializer.Serialize(opts)],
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
                                var sz = r.GetProperty("output_size").GetInt64();
                                item.RouteText = $"{r.GetProperty("route").GetString()} · saved {fname} ({FormatBytes(sz)})";
                                item.IsDone = true;
                                _setStatus($"Konvert: saved {fname}");
                                FileProcessed?.Invoke(item.OutputPath, "Konvert");
                            }
                            else if (ev == "error")
                            {
                                item.HasError = true;
                                item.ErrorMessage = r.GetProperty("error").GetString() ?? "Conversion failed.";
                            }
                        });
                    }
                }, item.CancelSource.Token);
        }
        catch (OperationCanceledException) { item.StageText = "Cancelled"; }
        catch (Exception ex) { item.HasError = true; item.ErrorMessage = ex.Message; }
        finally { item.IsRunning = false; UpdateState(); }
    }

    private async void AddFiles_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new Microsoft.Win32.OpenFileDialog { Multiselect = true, Title = "Select files to convert offline" };
        if (dlg.ShowDialog() == true) await AddFilesAsync(dlg.FileNames);
    }

    private void Panel_DragOver(object sender, System.Windows.DragEventArgs e)
    {
        e.Effects = e.Data.GetDataPresent(System.Windows.DataFormats.FileDrop) ? System.Windows.DragDropEffects.Copy : System.Windows.DragDropEffects.None;
        e.Handled = true;
    }

    private async void Panel_Drop(object sender, System.Windows.DragEventArgs e)
    {
        if (e.Data.GetData(System.Windows.DataFormats.FileDrop) is string[] files) await AddFilesAsync(files);
    }

    private void Preset_Checked(object sender, RoutedEventArgs e)
    {
        if (!IsLoaded) return;
        if (sender is System.Windows.Controls.RadioButton { Tag: string tag })
        {
            _activePreset = tag;
            foreach (var item in _items.Where(i => !i.IsRunning && !i.IsDone))
            {
                var sug = PickDefaultTarget(item);
                if (!string.IsNullOrEmpty(sug)) item.TargetExt = sug;
            }
        }
    }

    private void SetAll_Changed(object sender, SelectionChangedEventArgs e)
    {
        if (_suppressSetAll || SetAllCombo.SelectedIndex <= 0) return;
        var want = (SetAllCombo.SelectedItem?.ToString() ?? "").ToLowerInvariant();
        foreach (var item in _items.Where(i => !i.IsRunning))
            if (item.AvailableTargets.Any(t => string.Equals(t.Ext, want, StringComparison.OrdinalIgnoreCase)))
            { item.TargetExt = want; item.IsDone = false; item.HasError = false; }
        _suppressSetAll = true; SetAllCombo.SelectedIndex = 0; _suppressSetAll = false;
    }

    private void OutputDir_Click(object sender, RoutedEventArgs e)
    {
        using var dlg = new System.Windows.Forms.FolderBrowserDialog { Description = "Select output folder (Cancel to save beside source)" };
        if (dlg.ShowDialog() == System.Windows.Forms.DialogResult.OK && !string.IsNullOrWhiteSpace(dlg.SelectedPath))
        { _config.KonvertSaveBesideSource = false; _config.KonvertCustomOutputDir = dlg.SelectedPath; }
        else _config.KonvertSaveBesideSource = true;
        _configService.Save(_config);
        SyncOutputDirLabel();
    }

    private async void ConvertAll_Click(object sender, RoutedEventArgs e)
    {
        var pending = _items.Where(i => !i.IsRunning && !i.IsDone).ToList();
        _setStatus($"Konvert: converting {pending.Count} file(s)…");
        foreach (var item in pending) await ConvertItemAsync(item);
    }

    private async void MergePdf_Click(object sender, RoutedEventArgs e)
    {
        if (_items.Count < 2) return;
        var dlg = new Microsoft.Win32.SaveFileDialog { Title = "Save merged PDF", Filter = "PDF (*.pdf)|*.pdf", FileName = Path.GetFileNameWithoutExtension(_items[0].FileName) + "_merged.pdf", InitialDirectory = ResolveOutDir(_items[0].FilePath) };
        if (dlg.ShowDialog() != true) return;
        MergePdfButton.IsEnabled = false;
        try
        {
            string? err = null;
            await _bridge.StreamAsync(["--cmd", "konvert-merge-pdf", "--files-json", JsonSerializer.Serialize(_items.Select(i => i.FilePath).ToList()), "--out-path", dlg.FileName, "--options", "{\"page_size\":\"fit\"}"], doc =>
            {
                using (doc)
                {
                    var r = doc.RootElement;
                    var ev = r.GetProperty("event").GetString();
                    Dispatcher.Invoke(() =>
                    {
                        if (ev == "progress") _setStatus($"Konvert merge: {Math.Round(r.GetProperty("progress").GetDouble())}% · {r.GetProperty("stage").GetString()}");
                        else if (ev == "done") { _setStatus($"Merged PDF saved: {dlg.FileName}"); Process.Start("explorer.exe", $"/select,\"{dlg.FileName}\""); }
                        else if (ev == "error") err = r.GetProperty("error").GetString();
                    });
                }
            });
            if (err is not null) System.Windows.MessageBox.Show(err, "Merge Failed", MessageBoxButton.OK, MessageBoxImage.Warning);
        }
        finally { MergePdfButton.IsEnabled = _items.Count >= 2; }
    }

    private async void ContactSheet_Click(object sender, RoutedEventArgs e)
    {
        var imgs = _items.Where(i => ImageExts.Contains(Path.GetExtension(i.FilePath))).Select(i => i.FilePath).ToList();
        if (imgs.Count == 0) return;
        var gridTag = (GridCombo.SelectedItem as ComboBoxItem)?.Tag?.ToString() ?? "2x2";
        var parts = gridTag.Split('x');
        int cols = parts.Length == 2 && int.TryParse(parts[0], out var c) ? c : 2;
        int rows = parts.Length == 2 && int.TryParse(parts[1], out var r) ? r : 2;
        var dlg = new Microsoft.Win32.SaveFileDialog
        {
            Title = "Save Contact Sheet Grid",
            Filter = "PDF (*.pdf)|*.pdf|PNG Image (*.png)|*.png",
            FileName = $"contact_sheet_{gridTag}.pdf",
            InitialDirectory = ResolveOutDir(imgs[0])
        };
        if (dlg.ShowDialog() != true) return;
        var fmt = dlg.FileName.EndsWith(".png", StringComparison.OrdinalIgnoreCase) ? "png" : "pdf";
        ContactSheetButton.IsEnabled = false;
        try
        {
            string? err = null;
            var opts = JsonSerializer.Serialize(new { cols, rows, orientation = "portrait", show_captions = GridCaptionCheck.IsChecked == true, out_format = fmt });
            await _bridge.StreamAsync(["--cmd", "konvert-contact-sheet", "--files-json", JsonSerializer.Serialize(imgs), "--out-path", dlg.FileName, "--options", opts], doc =>
            {
                using (doc)
                {
                    var root = doc.RootElement;
                    var ev = root.GetProperty("event").GetString();
                    Dispatcher.Invoke(() =>
                    {
                        if (ev == "progress") _setStatus($"Contact sheet: {Math.Round(root.GetProperty("progress").GetDouble())}% · {root.GetProperty("stage").GetString()}");
                        else if (ev == "done")
                        {
                            var saved = root.GetProperty("output_path").GetString() ?? dlg.FileName;
                            _setStatus($"Contact sheet saved: {Path.GetFileName(saved)} ({root.GetProperty("route").GetString()})");
                            FileProcessed?.Invoke(saved, "Konvert");
                            Process.Start("explorer.exe", $"/select,\"{saved}\"");
                        }
                        else if (ev == "error") err = root.GetProperty("error").GetString();
                    });
                }
            });
            if (err is not null) System.Windows.MessageBox.Show(err, "Contact Sheet Failed", MessageBoxButton.OK, MessageBoxImage.Warning);
        }
        finally { UpdateState(); }
    }

    // --- Watch Folder ---
    private void InitWatchUi()
    {
        if (WatchDirLabel is null || WatchTargetCombo is null || WatchToggleBtn is null) return;
        WatchDirLabel.Text = string.IsNullOrWhiteSpace(_config.KonvertWatchDir)
            ? "Choose folder…"
            : Path.GetFileName(_config.KonvertWatchDir.TrimEnd('\\', '/'));
        for (int i = 0; i < WatchTargetCombo.Items.Count; i++)
            if (WatchTargetCombo.Items[i] is ComboBoxItem ci && string.Equals(ci.Tag?.ToString(), _config.KonvertWatchTargetExt, StringComparison.OrdinalIgnoreCase))
            { WatchTargetCombo.SelectedIndex = i; break; }
        if (_config.KonvertWatchEnabled && Directory.Exists(_config.KonvertWatchDir))
        {
            WatchToggleBtn.IsChecked = true;
            StartWatcher();
        }
    }

    private void WatchPickDir_Click(object sender, RoutedEventArgs e)
    {
        using var dlg = new System.Windows.Forms.FolderBrowserDialog { Description = "Select folder to watch for auto-conversion" };
        if (dlg.ShowDialog() != System.Windows.Forms.DialogResult.OK || string.IsNullOrWhiteSpace(dlg.SelectedPath)) return;
        _config.KonvertWatchDir = dlg.SelectedPath;
        _configService.Save(_config);
        WatchDirLabel.Text = Path.GetFileName(dlg.SelectedPath.TrimEnd('\\', '/'));
        if (WatchToggleBtn.IsChecked == true) StartWatcher();
    }

    private void WatchTarget_Changed(object sender, SelectionChangedEventArgs e)
    {
        if (_config is null || _configService is null || WatchTargetCombo is null) return;
        var t = (WatchTargetCombo.SelectedItem as ComboBoxItem)?.Tag?.ToString() ?? "jpg";
        _config.KonvertWatchTargetExt = t;
        _configService.Save(_config);
    }

    private void WatchToggle_Click(object sender, RoutedEventArgs e)
    {
        if (WatchToggleBtn.IsChecked == true)
        {
            if (string.IsNullOrWhiteSpace(_config.KonvertWatchDir) || !Directory.Exists(_config.KonvertWatchDir))
            {
                WatchPickDir_Click(sender, e);
                if (string.IsNullOrWhiteSpace(_config.KonvertWatchDir) || !Directory.Exists(_config.KonvertWatchDir))
                { WatchToggleBtn.IsChecked = false; return; }
            }
            _config.KonvertWatchEnabled = true;
            _configService.Save(_config);
            StartWatcher();
        }
        else
        {
            _config.KonvertWatchEnabled = false;
            _configService.Save(_config);
            StopWatcher();
        }
    }

    private void StartWatcher()
    {
        StopWatcher();
        if (string.IsNullOrWhiteSpace(_config.KonvertWatchDir) || !Directory.Exists(_config.KonvertWatchDir)) return;
        var outDir = Path.Combine(_config.KonvertWatchDir, "Converted");
        Directory.CreateDirectory(outDir);
        _watcher = new FileSystemWatcher(_config.KonvertWatchDir)
        {
            IncludeSubdirectories = false,
            NotifyFilter = NotifyFilters.FileName | NotifyFilters.CreationTime
        };
        _watcher.Created += OnWatchFileEvent;
        _watcher.Renamed += OnWatchFileEvent;
        _watcher.EnableRaisingEvents = true;
        WatchToggleBtn.Content = "Stop Watching";
        WatchStatusText.Text = $"Watching → {Path.GetFileName(_config.KonvertWatchDir)}\\Converted";
    }

    private void StopWatcher()
    {
        if (_watcher is not null)
        {
            _watcher.EnableRaisingEvents = false;
            _watcher.Dispose();
            _watcher = null;
        }
        if (WatchToggleBtn is not null) WatchToggleBtn.Content = "Start Watching";
        if (WatchStatusText is not null) WatchStatusText.Text = "Off (auto-converts into Converted\\)";
    }

    private async void OnWatchFileEvent(object sender, FileSystemEventArgs e)
    {
        var ext = Path.GetExtension(e.FullPath).ToLowerInvariant();
        if (ext is ".tmp" or ".crdownload" or ".part" || string.IsNullOrEmpty(ext)) return;
        var target = (_config.KonvertWatchTargetExt ?? "jpg").ToLowerInvariant();
        if (ext.TrimStart('.') == target) return;
        lock (_watchInFlight) { if (!_watchInFlight.Add(e.FullPath)) return; }
        try
        {
            await Task.Delay(700);
            if (!File.Exists(e.FullPath)) return;
            var outDir = Path.Combine(_config.KonvertWatchDir, "Converted");
            Directory.CreateDirectory(outDir);
            var doc = await _bridge.RunSingleAsync(["--cmd", "konvert-run", "--src", e.FullPath, "--dst-ext", target, "--out-dir", outDir, "--options", "{}"]);
            if (doc is not null)
            {
                using (doc)
                {
                    if (doc.RootElement.TryGetProperty("output_path", out var op))
                    {
                        var p = op.GetString() ?? "";
                        Dispatcher.Invoke(() =>
                        {
                            _setStatus($"Watch converted: {Path.GetFileName(e.FullPath)} → {Path.GetFileName(p)}");
                            if (!string.IsNullOrEmpty(p)) FileProcessed?.Invoke(p, "Konvert");
                        });
                    }
                }
            }
        }
        catch { }
        finally { lock (_watchInFlight) _watchInFlight.Remove(e.FullPath); }
    }

    private async void ConvertSingle_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: KonvertItem i }) await ConvertItemAsync(i); }
    private void CancelSingle_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: KonvertItem i }) i.CancelSource?.Cancel(); }
    private void OpenOutput_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: KonvertItem i } && File.Exists(i.OutputPath)) Process.Start(new ProcessStartInfo(i.OutputPath) { UseShellExecute = true }); }
    private void RevealOutput_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: KonvertItem i } && File.Exists(i.OutputPath)) Process.Start("explorer.exe", $"/select,\"{i.OutputPath}\""); }
    private void RemoveItem_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: KonvertItem i }) { i.CancelSource?.Cancel(); _items.Remove(i); } }
    private void MoveUp_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: KonvertItem i }) { var idx = _items.IndexOf(i); if (idx > 0) _items.Move(idx, idx - 1); } }
    private void MoveDown_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: KonvertItem i }) { var idx = _items.IndexOf(i); if (idx >= 0 && idx < _items.Count - 1) _items.Move(idx, idx + 1); } }
    private void ClearDone_Click(object sender, RoutedEventArgs e) { foreach (var d in _items.Where(i => i.IsDone).ToList()) _items.Remove(d); }
    private void ClearAll_Click(object sender, RoutedEventArgs e) { CancelAll(); _items.Clear(); }
}
