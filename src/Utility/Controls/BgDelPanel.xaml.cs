using System.Collections.ObjectModel;
using System.Diagnostics;
using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using Utility.Models;
using Utility.Services;

namespace Utility.Controls;

public partial class BgDelPanel : System.Windows.Controls.UserControl
{
    private readonly UtilityConfigService _configService;
    private readonly UtilityConfig _config;
    private readonly PythonBridge _bridge;
    private readonly Action<string> _setStatus;
    private readonly ObservableCollection<BgDelItem> _items = [];
    private bool _loadingConfig = true;

    // Brush touch-up state
    private WriteableBitmap? _editBmp;
    private byte[]? _origPixels;
    private int _bmpW;
    private int _bmpH;
    private int _stride;
    private readonly Stack<byte[]> _undoStack = new();
    private bool _isPainting;
    private System.Windows.Point? _lastPaintPt;
    private string _brushItemPath = "";
    private bool _brushDirty;

    public event Action<string>? SendToKonvertRequested;
    public event Action<string>? SendToEdidSlateRequested;
    public event Action<string>? SendToKyuerLogoRequested;
    public event Action<string, string>? FileProcessed;

    public BgDelPanel(UtilityConfigService configService, UtilityConfig config, PythonBridge bridge, Action<string> setStatus)
    {
        _configService = configService;
        _config = config;
        _bridge = bridge;
        _setStatus = setStatus;
        InitializeComponent();

        _loadingConfig = true;
        SelectByTag(ModelCombo, config.BgDelModel);
        SelectByTag(BgModeCombo, config.BgDelMode);
        SelectByTag(FormatCombo, config.BgDelFormat);
        DecontamCheck.IsChecked = config.BgDelDecontaminate;
        MattingCheck.IsChecked = config.BgDelAlphaMatting;
        AutoCropCheck.IsChecked = config.BgDelAutoCrop;
        _loadingConfig = false;

        QueueListBox.ItemsSource = _items;
        _items.CollectionChanged += (_, _) => UpdateState();
        SyncOutputDirLabel();
        UpdateState();
    }

    public void ApplyPreset(string? mode)
    {
        if (mode == "sticker")
        {
            SelectByTag(BgModeCombo, "transparent");
            SelectByTag(FormatCombo, "png");
            SelectByTag(OutlineCombo, "12");
            ShadowCheck.IsChecked = true;
        }
        else if (mode == "transparent")
        {
            SelectByTag(BgModeCombo, "transparent");
            SelectByTag(FormatCombo, "png");
        }
    }

    public void SyncOutputDirLabel()
    {
        if (_config.BgDelSaveBesideSource || string.IsNullOrWhiteSpace(_config.BgDelCustomOutputDir))
            OutputDirLabel.Text = "Beside source";
        else
            OutputDirLabel.Text = Path.GetFileName(_config.BgDelCustomOutputDir.TrimEnd('\\', '/'));
    }

    public void AddImages(IEnumerable<string> paths)
    {
        var allowed = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif", ".heic", ".heif", ".avif" };
        foreach (var raw in paths)
        {
            if (!File.Exists(raw) || !allowed.Contains(Path.GetExtension(raw))) continue;
            if (_items.Any(i => string.Equals(i.FilePath, raw, StringComparison.OrdinalIgnoreCase))) continue;
            var fi = new FileInfo(raw);
            _items.Add(new BgDelItem { FilePath = fi.FullName, FileName = fi.Name, SizeText = FormatBytes(fi.Length), DetailText = "Pending" });
        }
        UpdateState();
        if (QueueListBox.SelectedItem is null && _items.Count > 0) QueueListBox.SelectedIndex = _items.Count - 1;
    }

    public void CancelAll() { foreach (var i in _items) i.CancelSource?.Cancel(); }

    private static void SelectByTag(System.Windows.Controls.ComboBox cb, string tag)
    {
        for (int i = 0; i < cb.Items.Count; i++)
            if (cb.Items[i] is ComboBoxItem ci && string.Equals(ci.Tag?.ToString(), tag, StringComparison.OrdinalIgnoreCase))
            { cb.SelectedIndex = i; return; }
    }

    private static string TagOf(System.Windows.Controls.ComboBox cb, string fallback) => (cb.SelectedItem as ComboBoxItem)?.Tag?.ToString() ?? fallback;

    private static string FormatBytes(long bytes)
    {
        if (bytes < 1024) return $"{bytes} B";
        string[] u = ["KB", "MB", "GB"];
        double v = bytes / 1024.0;
        int i = 0;
        while (v >= 1024 && i < u.Length - 1) { v /= 1024; i++; }
        return $"{(v >= 10 ? v.ToString("0.0") : v.ToString("0.00"))} {u[i]}";
    }

    private void UpdateState()
    {
        var has = _items.Count > 0;
        EmptyState.Visibility = has ? Visibility.Collapsed : Visibility.Visible;
        QueueListBox.Visibility = has ? Visibility.Visible : Visibility.Collapsed;
        RemoveAllButton.IsEnabled = _items.Any(i => !i.IsRunning && !i.IsDone);
    }

    private void Options_Changed(object sender, RoutedEventArgs e)
    {
        if (_loadingConfig || _config is null || _configService is null || ModelCombo is null || BgModeCombo is null || FormatCombo is null || DecontamCheck is null || MattingCheck is null || AutoCropCheck is null) return;
        _config.BgDelModel = TagOf(ModelCombo, "birefnet-general-lite");
        _config.BgDelMode = TagOf(BgModeCombo, "transparent");
        _config.BgDelFormat = TagOf(FormatCombo, "png");
        _config.BgDelDecontaminate = DecontamCheck.IsChecked == true;
        _config.BgDelAlphaMatting = MattingCheck.IsChecked == true;
        _config.BgDelAutoCrop = AutoCropCheck.IsChecked == true;
        _configService.Save(_config);
    }

    private string ResolveOutDir(string srcPath)
    {
        if (!_config.BgDelSaveBesideSource && !string.IsNullOrWhiteSpace(_config.BgDelCustomOutputDir))
        { Directory.CreateDirectory(_config.BgDelCustomOutputDir); return _config.BgDelCustomOutputDir; }
        return Path.GetDirectoryName(srcPath) ?? Environment.GetFolderPath(Environment.SpecialFolder.MyPictures);
    }

    private async Task ProcessItemAsync(BgDelItem item)
    {
        if (item.IsRunning) return;
        item.CancelSource?.Dispose();
        item.CancelSource = new CancellationTokenSource();
        item.IsRunning = true; item.IsDone = false; item.HasError = false; item.ErrorMessage = "";
        item.Progress = 3; item.StageText = "Starting…";
        UpdateState();

        var outlinePx = OutlineCombo is null ? 0 : (int.TryParse(TagOf(OutlineCombo, "0"), out var op) ? op : 0);
        var optsJson = JsonSerializer.Serialize(new
        {
            model = _config.BgDelModel,
            bg_mode = _config.BgDelMode,
            out_format = _config.BgDelFormat,
            decontaminate = _config.BgDelDecontaminate,
            alpha_matting = _config.BgDelAlphaMatting,
            auto_crop = _config.BgDelAutoCrop,
            sticker_outline = outlinePx,
            outline_color = "#FFFFFF",
            drop_shadow = ShadowCheck?.IsChecked == true
        });

        try
        {
            await _bridge.StreamAsync(
                ["--cmd", "bgdel-remove", "--src", item.FilePath, "--out-dir", ResolveOutDir(item.FilePath), "--options", optsJson],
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
                                var ms = r.GetProperty("elapsed_ms").GetInt32();
                                item.DetailText = $"Saved {fname} ({ms / 1000.0:0.0}s)";
                                item.IsDone = true; item.StageText = "Done";
                                _brushItemPath = "";
                                _setStatus($"BgDel: saved {fname}");
                                FileProcessed?.Invoke(item.OutputPath, "BgDel");
                                if (QueueListBox.SelectedItem == item) RefreshPreview();
                            }
                            else if (ev == "error") { item.HasError = true; item.ErrorMessage = r.GetProperty("error").GetString() ?? "Failed."; }
                        });
                    }
                }, item.CancelSource.Token);
        }
        catch (OperationCanceledException) { item.StageText = "Cancelled"; }
        catch (Exception ex) { item.HasError = true; item.ErrorMessage = ex.Message; }
        finally { item.IsRunning = false; UpdateState(); }
    }

    private void RefreshPreview()
    {
        if (QueueListBox is null || PreviewImage is null || PreviewPlaceholder is null || SendKonvertBtn is null || ViewAfter is null) return;
        if (QueueListBox.SelectedItem is not BgDelItem item)
        {
            PreviewImage.Visibility = Visibility.Collapsed;
            PreviewPlaceholder.Visibility = Visibility.Visible;
            SendKonvertBtn.IsEnabled = CopyPngBtn.IsEnabled = SendEdidSlateBtn.IsEnabled = SendKyuerLogoBtn.IsEnabled = false;
            BrushUndoBtn.IsEnabled = BrushSaveBtn.IsEnabled = false;
            return;
        }
        var doneOk = item.IsDone && File.Exists(item.OutputPath);
        SendKonvertBtn.IsEnabled = CopyPngBtn.IsEnabled = SendEdidSlateBtn.IsEnabled = SendKyuerLogoBtn.IsEnabled = doneOk;
        var showAfter = ViewAfter.IsChecked == true && doneOk;
        var path = showAfter ? item.OutputPath : item.FilePath;
        if (!File.Exists(path)) { PreviewImage.Visibility = Visibility.Collapsed; PreviewPlaceholder.Visibility = Visibility.Visible; return; }

        if (showAfter && _brushItemPath == item.OutputPath && _editBmp is not null)
        {
            PreviewImage.Source = _editBmp;
            PreviewImage.Visibility = Visibility.Visible;
            PreviewPlaceholder.Visibility = Visibility.Collapsed;
            return;
        }

        try
        {
            var bmp = new BitmapImage();
            bmp.BeginInit();
            bmp.CacheOption = BitmapCacheOption.OnLoad;
            bmp.UriSource = new Uri(path);
            bmp.EndInit();
            bmp.Freeze();
            PreviewImage.Source = bmp;
            PreviewImage.Visibility = Visibility.Visible;
            PreviewPlaceholder.Visibility = Visibility.Collapsed;
            if (showAfter && _brushItemPath != item.OutputPath)
                InitBrushBuffers(item.FilePath, item.OutputPath);
        }
        catch
        {
            PreviewImage.Visibility = Visibility.Collapsed;
            PreviewPlaceholder.Visibility = Visibility.Visible;
        }
    }

    private void InitBrushBuffers(string origPath, string outPath)
    {
        _undoStack.Clear();
        _brushDirty = false;
        BrushUndoBtn.IsEnabled = false;
        BrushSaveBtn.IsEnabled = false;
        _editBmp = null;
        _origPixels = null;
        _brushItemPath = outPath;
        try
        {
            var outBmp = new BitmapImage();
            outBmp.BeginInit();
            outBmp.CacheOption = BitmapCacheOption.OnLoad;
            outBmp.UriSource = new Uri(outPath);
            outBmp.EndInit();
            outBmp.Freeze();

            var convOut = new FormatConvertedBitmap(outBmp, PixelFormats.Pbgra32, null, 0);
            _editBmp = new WriteableBitmap(convOut);
            _bmpW = _editBmp.PixelWidth;
            _bmpH = _editBmp.PixelHeight;
            _stride = _bmpW * 4;

            if (File.Exists(origPath))
            {
                var origBmp = new BitmapImage();
                origBmp.BeginInit();
                origBmp.CacheOption = BitmapCacheOption.OnLoad;
                origBmp.UriSource = new Uri(origPath);
                origBmp.EndInit();
                origBmp.Freeze();

                BitmapSource matched = origBmp;
                if (origBmp.PixelWidth != _bmpW || origBmp.PixelHeight != _bmpH)
                {
                    var scaleX = _bmpW / (double)origBmp.PixelWidth;
                    var scaleY = _bmpH / (double)origBmp.PixelHeight;
                    matched = new TransformedBitmap(origBmp, new ScaleTransform(scaleX, scaleY));
                }
                var convOrig = new FormatConvertedBitmap(matched, PixelFormats.Pbgra32, null, 0);
                _origPixels = new byte[_stride * _bmpH];
                convOrig.CopyPixels(_origPixels, _stride, 0);
            }
        }
        catch
        {
            _editBmp = null;
            _origPixels = null;
        }
    }

    private bool IsBrushActive() =>
        _editBmp is not null && ViewAfter.IsChecked == true && (BrushErase.IsChecked == true || BrushRestore.IsChecked == true);

    private void BrushMode_Changed(object sender, RoutedEventArgs e)
    {
        if (PreviewHost is null || QueueListBox is null) return;
        PreviewHost.Cursor = (BrushErase.IsChecked == true || BrushRestore.IsChecked == true)
            ? System.Windows.Input.Cursors.Cross
            : System.Windows.Input.Cursors.Arrow;
        if (IsBrushActive() && _editBmp is not null)
            PreviewImage.Source = _editBmp;
    }

    private System.Windows.Point? MapMouseToPixel(System.Windows.Point pt)
    {
        if (_editBmp is null || PreviewHost.ActualWidth <= 0 || PreviewHost.ActualHeight <= 0) return null;
        double cw = PreviewHost.ActualWidth, ch = PreviewHost.ActualHeight;
        double scale = Math.Min(cw / _bmpW, ch / _bmpH);
        double dw = _bmpW * scale, dh = _bmpH * scale;
        double ox = (cw - dw) / 2.0, oy = (ch - dh) / 2.0;
        double px = (pt.X - ox) / scale;
        double py = (pt.Y - oy) / scale;
        if (px < -4 || py < -4 || px > _bmpW + 4 || py > _bmpH + 4) return null;
        return new System.Windows.Point(Math.Clamp(px, 0, _bmpW - 1), Math.Clamp(py, 0, _bmpH - 1));
    }

    private void Preview_MouseDown(object sender, MouseButtonEventArgs e)
    {
        if (!IsBrushActive() || _editBmp is null) return;
        var px = MapMouseToPixel(e.GetPosition(PreviewHost));
        if (px is null) return;

        // Snapshot for undo (up to 12 levels)
        var snap = new byte[_stride * _bmpH];
        _editBmp.CopyPixels(snap, _stride, 0);
        if (_undoStack.Count >= 12)
        {
            var list = _undoStack.ToList();
            list.RemoveAt(list.Count - 1);
            _undoStack.Clear();
            for (int i = list.Count - 1; i >= 0; i--) _undoStack.Push(list[i]);
        }
        _undoStack.Push(snap);
        BrushUndoBtn.IsEnabled = true;

        _isPainting = true;
        _lastPaintPt = px;
        PreviewImage.Source = _editBmp;
        PreviewHost.CaptureMouse();
        PaintCircle(px.Value.X, px.Value.Y);
    }

    private void Preview_MouseMove(object sender, System.Windows.Input.MouseEventArgs e)
    {
        if (!_isPainting || _editBmp is null) return;
        var px = MapMouseToPixel(e.GetPosition(PreviewHost));
        if (px is null) return;
        if (_lastPaintPt is not null)
        {
            var a = _lastPaintPt.Value;
            var b = px.Value;
            double dx = b.X - a.X, dy = b.Y - a.Y;
            double dist = Math.Sqrt(dx * dx + dy * dy);
            int steps = Math.Max(1, (int)(dist / Math.Max(1, BrushSizeSlider.Value * 0.25)));
            for (int i = 1; i <= steps; i++)
                PaintCircle(a.X + (b.X - a.X) * i / steps, a.Y + (b.Y - a.Y) * i / steps);
        }
        _lastPaintPt = px;
    }

    private void Preview_MouseUp(object sender, MouseButtonEventArgs e)
    {
        if (!_isPainting) return;
        _isPainting = false;
        _lastPaintPt = null;
        PreviewHost.ReleaseMouseCapture();
    }

    private void PaintCircle(double cx, double cy)
    {
        if (_editBmp is null) return;
        var erase = BrushErase.IsChecked == true;
        if (!erase && _origPixels is null) return;

        int r = Math.Max(3, (int)Math.Round(BrushSizeSlider.Value * Math.Max(_bmpW, _bmpH) / 700.0));
        int x0 = Math.Max(0, (int)cx - r);
        int y0 = Math.Max(0, (int)cy - r);
        int x1 = Math.Min(_bmpW - 1, (int)cx + r);
        int y1 = Math.Min(_bmpH - 1, (int)cy + r);
        int bw = x1 - x0 + 1;
        int bh = y1 - y0 + 1;
        if (bw <= 0 || bh <= 0) return;

        int bStride = bw * 4;
        var patch = new byte[bStride * bh];
        _editBmp.CopyPixels(new Int32Rect(x0, y0, bw, bh), patch, bStride, 0);
        int r2 = r * r;
        for (int py = 0; py < bh; py++)
        {
            int y = y0 + py;
            int dy = y - (int)cy;
            int pRow = py * bStride;
            int origRow = y * _stride;
            for (int px = 0; px < bw; px++)
            {
                int x = x0 + px;
                int dx = x - (int)cx;
                if (dx * dx + dy * dy > r2) continue;
                int pOff = pRow + px * 4;
                if (erase)
                {
                    patch[pOff] = 0; patch[pOff + 1] = 0; patch[pOff + 2] = 0; patch[pOff + 3] = 0;
                }
                else
                {
                    int o = origRow + x * 4;
                    patch[pOff] = _origPixels![o];
                    patch[pOff + 1] = _origPixels[o + 1];
                    patch[pOff + 2] = _origPixels[o + 2];
                    patch[pOff + 3] = _origPixels[o + 3];
                }
            }
        }
        _editBmp.WritePixels(new Int32Rect(x0, y0, bw, bh), patch, bStride, 0);
        _brushDirty = true;
        BrushSaveBtn.IsEnabled = true;
    }

    private void BrushUndo_Click(object sender, RoutedEventArgs e)
    {
        if (_editBmp is null || _undoStack.Count == 0) return;
        var snap = _undoStack.Pop();
        _editBmp.WritePixels(new Int32Rect(0, 0, _bmpW, _bmpH), snap, _stride, 0);
        BrushUndoBtn.IsEnabled = _undoStack.Count > 0;
    }

    private void BrushSave_Click(object sender, RoutedEventArgs e)
    {
        if (_editBmp is null || string.IsNullOrEmpty(_brushItemPath)) return;
        try
        {
            using var fs = new FileStream(_brushItemPath, FileMode.Create);
            var enc = new PngBitmapEncoder();
            enc.Frames.Add(BitmapFrame.Create(_editBmp));
            enc.Save(fs);
            _brushDirty = false;
            BrushSaveBtn.IsEnabled = false;
            _setStatus($"BgDel: saved touch-up to {Path.GetFileName(_brushItemPath)}");
        }
        catch (Exception ex) { _setStatus($"Save failed: {ex.Message}"); }
    }

    private void CopyPng_Click(object sender, RoutedEventArgs e)
    {
        if (QueueListBox.SelectedItem is not BgDelItem item || !File.Exists(item.OutputPath)) return;
        try
        {
            var data = new System.Windows.DataObject();
            BitmapSource bmp = (_brushItemPath == item.OutputPath && _editBmp is not null && _brushDirty)
                ? _editBmp
                : new BitmapImage(new Uri(item.OutputPath));
            data.SetImage(bmp);

            byte[] pngBytes;
            if (_brushItemPath == item.OutputPath && _editBmp is not null && _brushDirty)
            {
                using var ms = new MemoryStream();
                var enc = new PngBitmapEncoder();
                enc.Frames.Add(BitmapFrame.Create(_editBmp));
                enc.Save(ms);
                pngBytes = ms.ToArray();
            }
            else
            {
                pngBytes = File.ReadAllBytes(item.OutputPath);
            }
            data.SetData("PNG", new MemoryStream(pngBytes), false);
            System.Windows.Clipboard.SetDataObject(data, true);
            _setStatus($"Copied transparent PNG: {Path.GetFileName(item.OutputPath)}");
        }
        catch (Exception ex) { _setStatus($"Copy failed: {ex.Message}"); }
    }

    private void AddImages_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new Microsoft.Win32.OpenFileDialog { Multiselect = true, Title = "Select images for background removal", Filter = "Images|*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.tiff;*.heic;*.avif|All files|*.*" };
        if (dlg.ShowDialog() == true) AddImages(dlg.FileNames);
    }

    private void Panel_DragOver(object sender, System.Windows.DragEventArgs e)
    { e.Effects = e.Data.GetDataPresent(System.Windows.DataFormats.FileDrop) ? System.Windows.DragDropEffects.Copy : System.Windows.DragDropEffects.None; e.Handled = true; }

    private void Panel_Drop(object sender, System.Windows.DragEventArgs e)
    { if (e.Data.GetData(System.Windows.DataFormats.FileDrop) is string[] files) AddImages(files); }

    private void OutputDir_Click(object sender, RoutedEventArgs e)
    {
        using var dlg = new System.Windows.Forms.FolderBrowserDialog { Description = "Select BgDel output folder (Cancel to save beside source)" };
        if (dlg.ShowDialog() == System.Windows.Forms.DialogResult.OK && !string.IsNullOrWhiteSpace(dlg.SelectedPath))
        { _config.BgDelSaveBesideSource = false; _config.BgDelCustomOutputDir = dlg.SelectedPath; }
        else _config.BgDelSaveBesideSource = true;
        _configService.Save(_config);
        SyncOutputDirLabel();
    }

    private async void RemoveAll_Click(object sender, RoutedEventArgs e)
    {
        var pending = _items.Where(i => !i.IsRunning && !i.IsDone).ToList();
        _setStatus($"BgDel: processing {pending.Count} image(s)…");
        foreach (var item in pending) await ProcessItemAsync(item);
    }

    private async void RemoveSingle_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: BgDelItem i }) await ProcessItemAsync(i); }
    private void CancelSingle_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: BgDelItem i }) i.CancelSource?.Cancel(); }
    private void OpenOutput_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: BgDelItem i } && File.Exists(i.OutputPath)) Process.Start(new ProcessStartInfo(i.OutputPath) { UseShellExecute = true }); }
    private void RevealOutput_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: BgDelItem i } && File.Exists(i.OutputPath)) Process.Start("explorer.exe", $"/select,\"{i.OutputPath}\""); }
    private void DeleteItem_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: BgDelItem i }) { i.CancelSource?.Cancel(); _items.Remove(i); RefreshPreview(); } }
    private void ClearAll_Click(object sender, RoutedEventArgs e) { CancelAll(); _items.Clear(); RefreshPreview(); }
    private void Queue_SelectionChanged(object sender, SelectionChangedEventArgs e) => RefreshPreview();
    private void PreviewMode_Changed(object sender, RoutedEventArgs e) => RefreshPreview();
    private void SendToKonvert_Click(object sender, RoutedEventArgs e) { if (QueueListBox.SelectedItem is BgDelItem i && i.IsDone && File.Exists(i.OutputPath)) SendToKonvertRequested?.Invoke(i.OutputPath); }
    private void SendToEdidSlate_Click(object sender, RoutedEventArgs e) { if (QueueListBox.SelectedItem is BgDelItem i && i.IsDone && File.Exists(i.OutputPath)) SendToEdidSlateRequested?.Invoke(i.OutputPath); }
    private void SendToKyuerLogo_Click(object sender, RoutedEventArgs e) { if (QueueListBox.SelectedItem is BgDelItem i && i.IsDone && File.Exists(i.OutputPath)) SendToKyuerLogoRequested?.Invoke(i.OutputPath); }
}
