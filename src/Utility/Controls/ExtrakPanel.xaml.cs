using System.Collections.ObjectModel;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using Utility.Services;
using Utility.Views;

namespace Utility.Controls;

public sealed class QrResultItem
{
    public string Format { get; init; } = "";
    public string Kind { get; init; } = "text";
    public string KindLabel => Kind.ToUpperInvariant();
    public string Text { get; init; } = "";
    public string Summary { get; init; } = "";
    public Visibility OpenVisibility => Kind is "url" or "email" ? Visibility.Visible : Visibility.Collapsed;
}

public partial class ExtrakPanel : System.Windows.Controls.UserControl
{
    private readonly UtilityConfigService _configService;
    private readonly UtilityConfig _config;
    private readonly PythonBridge _bridge;
    private readonly Action<string> _setStatus;
    private readonly ObservableCollection<QrResultItem> _qrResults = [];
    private readonly List<string> _pickedHexes = [];

    private bool _loading = true;
    private string _currentPath = "";
    private string _ocrSourcePath = "";
    private int _pdfPage = 1;
    private int _pdfTotalPages = 1;
    private Rect? _normCrop;
    private System.Windows.Point _dragStart;
    private bool _isSelecting;

    private string _lastCssPalette = "";
    private string _lastJsonPalette = "";
    private string _lastSigOutput = "";
    private string _lastOutputFolderOrFile = "";
    private string _trPlain = "";
    private string _trTimestamped = "";
    private string _trSrt = "";
    private string _trVtt = "";

    private BitmapSource? _colorBitmap;
    private CancellationTokenSource? _activeCts;
    private string _returnEditTarget = "";

    public event Action<string, string>? FileProcessed;
    public event Action<string, string>? StampInEditRequested;
    public event Action<string>? SendQrToKyuerRequested;

    public ExtrakPanel(UtilityConfigService configService, UtilityConfig config, PythonBridge bridge, Action<string> setStatus)
    {
        _configService = configService;
        _config = config;
        _bridge = bridge;
        _setStatus = setStatus;
        InitializeComponent();

        QrResultsList.ItemsSource = _qrResults;
        OcrEngineStatus.Text = WinOcrService.GetStatusText();

        _loading = true;
        SelectByTag(WhisperModelCombo, config.ExtrakWhisperModel);
        SelectByTag(WhisperLangCombo, config.ExtrakWhisperLang);
        _loading = false;

        SyncOutputDirLabel();
    }

    public void SyncOutputDirLabel()
    {
        if (OutputDirLabel is null) return;
        if (_config.ExtrakSaveBesideSource || string.IsNullOrWhiteSpace(_config.ExtrakCustomOutputDir))
            OutputDirLabel.Text = "Beside source";
        else
            OutputDirLabel.Text = Path.GetFileName(_config.ExtrakCustomOutputDir.TrimEnd('\\', '/'));
    }

    public void CancelAll()
    {
        _activeCts?.Cancel();
    }

    public void BeginExtractForEdit(string targetDesc)
    {
        _returnEditTarget = targetDesc;
        ChipSignature.IsChecked = true;
        if (SigReturnBanner is not null && SigReturnBannerText is not null && SigReturnUseBtn is not null)
        {
            SigReturnBanner.Visibility = Visibility.Visible;
            SigReturnBannerText.Text = string.IsNullOrWhiteSpace(targetDesc)
                ? "Extracting signature for Edit — load a photo/scan/PDF and click Extract Signature."
                : $"Extracting signature for Edit ({targetDesc}) — load a photo/scan/PDF and click Extract Signature.";
            SigReturnUseBtn.IsEnabled = !string.IsNullOrEmpty(_lastSigOutput) && File.Exists(_lastSigOutput);
        }
    }

    public void ApplyPreset(string? preset)
    {
        var p = (preset ?? "ocr").ToLowerInvariant();
        if (p == "colors" || p == "palette") ChipColors.IsChecked = true;
        else if (p == "signature") ChipSignature.IsChecked = true;
        else if (p == "qr") ChipQr.IsChecked = true;
        else if (p == "transcribe") ChipTranscribe.IsChecked = true;
        else if (p is "assets" or "metadata" or "smart") ChipAssets.IsChecked = true;
        else ChipOcr.IsChecked = true;

        if (p == "snip-ocr") Dispatcher.BeginInvoke(() => RunScreenSnip("ocr"));
        else if (p == "snip-qr") Dispatcher.BeginInvoke(() => RunScreenSnip("qr"));
        else if (p == "snip-color") Dispatcher.BeginInvoke(() => RunScreenSnip("color"));
    }

    public void LoadFile(string path, string? preset = null)
    {
        if (!File.Exists(path)) return;
        _currentPath = Path.GetFullPath(path);
        LoadedFileLabel.Text = Path.GetFileName(_currentPath);
        LoadedFileLabel.ToolTip = _currentPath;
        _normCrop = null;
        OcrSelectRect.Visibility = Visibility.Collapsed;
        OcrSelectionHint.Text = "Drag on image to select area (or run full)";

        var ext = Path.GetExtension(_currentPath).ToLowerInvariant();
        if (!string.IsNullOrWhiteSpace(preset)) ApplyPreset(preset);

        if (ext is ".png" or ".jpg" or ".jpeg" or ".webp" or ".bmp" or ".tiff" or ".tif" or ".heic" or ".heif" or ".avif" or ".gif")
        {
            _ocrSourcePath = _currentPath;
            PdfPageBar.Visibility = Visibility.Collapsed;
            LoadImagePreviews(_currentPath);
            if (string.IsNullOrWhiteSpace(preset)) ChipOcr.IsChecked = true;
        }
        else if (ext == ".pdf")
        {
            _pdfPage = 1;
            _ = LoadPdfPreviewAsync(_pdfPage);
            if (string.IsNullOrWhiteSpace(preset)) ChipAssets.IsChecked = true;
        }
        else if (ext is ".mp4" or ".mkv" or ".mov" or ".avi" or ".webm" or ".mp3" or ".wav" or ".m4a" or ".flac" or ".ogg" or ".opus" or ".aac" or ".wma")
        {
            if (string.IsNullOrWhiteSpace(preset)) ChipTranscribe.IsChecked = true;
            TranscribeStageText.Text = $"Ready to transcribe: {Path.GetFileName(_currentPath)}";
        }
        else
        {
            if (string.IsNullOrWhiteSpace(preset)) ChipAssets.IsChecked = true;
            AssetsSummaryLabel.Text = $"Loaded: {Path.GetFileName(_currentPath)}";
        }

        _setStatus($"Extrak: loaded {Path.GetFileName(_currentPath)}");
    }

    public async void RunScreenSnip(string kind)
    {
        await Task.Delay(120);
        if (kind == "color")
        {
            var win = new ScreenSnipWindow(SnipMode.ColorPicker);
            if (win.ShowDialog() == true)
            {
                var c = win.PickedColor;
                ChipColors.IsChecked = true;
                AddPickedColor(c);
                _setStatus($"Extrak: picked #{c.R:X2}{c.G:X2}{c.B:X2} (copied to clipboard)");
            }
            return;
        }

        var hint = kind == "qr" ? "Drag over a QR code or barcode · Esc to cancel" : "Drag over text to OCR · Esc to cancel";
        var snipWin = new ScreenSnipWindow(SnipMode.Region, hint);
        if (snipWin.ShowDialog() == true && !string.IsNullOrEmpty(snipWin.CapturedImagePath))
        {
            LoadFile(snipWin.CapturedImagePath, kind == "qr" ? "qr" : "ocr");
            if (kind == "qr") await ScanQrInternalAsync(snipWin.CapturedImagePath);
            else await RunOcrInternalAsync(snipWin.CapturedImagePath, null);
        }
    }

    private string ResolveOutDir()
    {
        if (!_config.ExtrakSaveBesideSource && !string.IsNullOrWhiteSpace(_config.ExtrakCustomOutputDir))
        {
            Directory.CreateDirectory(_config.ExtrakCustomOutputDir);
            return _config.ExtrakCustomOutputDir;
        }
        if (!string.IsNullOrEmpty(_currentPath))
            return Path.GetDirectoryName(_currentPath) ?? Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
        return Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
    }

    private void LoadImagePreviews(string imagePath)
    {
        try
        {
            var bmp = new BitmapImage();
            bmp.BeginInit();
            bmp.CacheOption = BitmapCacheOption.OnLoad;
            bmp.UriSource = new Uri(imagePath);
            bmp.EndInit();
            bmp.Freeze();

            _colorBitmap = bmp;
            OcrPreviewImage.Source = bmp;
            OcrPreviewImage.Visibility = Visibility.Visible;
            OcrPlaceholder.Visibility = Visibility.Collapsed;

            ColorPreviewImage.Source = bmp;
            ColorPreviewImage.Visibility = Visibility.Visible;
            ColorPlaceholder.Visibility = Visibility.Collapsed;

            SigSrcImage.Source = bmp;
            SigSrcImage.Visibility = Visibility.Visible;
            SigSrcPlaceholder.Visibility = Visibility.Collapsed;

            QrPreviewImage.Source = bmp;
            QrPreviewImage.Visibility = Visibility.Visible;
            QrPlaceholder.Visibility = Visibility.Collapsed;
        }
        catch (Exception ex)
        {
            _setStatus($"Preview unavailable: {ex.Message}");
        }
    }

    private async Task LoadPdfPreviewAsync(int page)
    {
        try
        {
            var probe = await _bridge.RunSingleAsync(["--cmd", "edit-probe", "--src", _currentPath]);
            if (probe is not null)
            {
                using (probe)
                {
                    if (probe.RootElement.TryGetProperty("data", out var d))
                    {
                        if (d.TryGetProperty("page_count", out var pc1)) _pdfTotalPages = Math.Max(1, pc1.GetInt32());
                        else if (d.TryGetProperty("pages", out var pc2)) _pdfTotalPages = Math.Max(1, pc2.GetInt32());
                    }
                }
            }
            _pdfPage = Math.Clamp(page, 1, _pdfTotalPages);
            var dir = Path.Combine(_configService.AppDataDir, "previews");
            Directory.CreateDirectory(dir);
            var outPng = Path.Combine(dir, "extrak_pdf_page.png");
            var opts = JsonSerializer.Serialize(new { page = _pdfPage, dpi = 150 });
            var prev = await _bridge.RunSingleAsync(["--cmd", "edit-pdf-preview", "--src", _currentPath, "--out-path", outPng, "--options", opts]);
            if (prev is not null) prev.Dispose();
            if (File.Exists(outPng))
            {
                _ocrSourcePath = outPng;
                PdfPageLabel.Text = $"{_pdfPage} / {_pdfTotalPages}";
                PdfPageBar.Visibility = Visibility.Visible;
                LoadImagePreviews(outPng);
            }
        }
        catch (Exception ex) { _setStatus($"PDF preview failed: {ex.Message}"); }
    }

    private void Mode_Checked(object sender, RoutedEventArgs e)
    {
        if (_loading || ViewOcr is null || ViewColors is null || ViewSignature is null || ViewQr is null || ViewTranscribe is null || ViewAssets is null) return;
        ViewOcr.Visibility = sender == ChipOcr ? Visibility.Visible : Visibility.Collapsed;
        ViewColors.Visibility = sender == ChipColors ? Visibility.Visible : Visibility.Collapsed;
        ViewSignature.Visibility = sender == ChipSignature ? Visibility.Visible : Visibility.Collapsed;
        ViewQr.Visibility = sender == ChipQr ? Visibility.Visible : Visibility.Collapsed;
        ViewTranscribe.Visibility = sender == ChipTranscribe ? Visibility.Visible : Visibility.Collapsed;
        ViewAssets.Visibility = sender == ChipAssets ? Visibility.Visible : Visibility.Collapsed;
    }

    private static void SelectByTag(System.Windows.Controls.ComboBox cb, string tag)
    {
        for (int i = 0; i < cb.Items.Count; i++)
            if (cb.Items[i] is ComboBoxItem ci && string.Equals(ci.Tag?.ToString(), tag, StringComparison.OrdinalIgnoreCase))
            { cb.SelectedIndex = i; return; }
    }

    private static string TagOf(System.Windows.Controls.ComboBox cb, string fallback) => (cb.SelectedItem as ComboBoxItem)?.Tag?.ToString() ?? fallback;

    private void LoadFile_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new Microsoft.Win32.OpenFileDialog { Title = "Select any image, PDF, Office doc, video, or audio file" };
        if (dlg.ShowDialog() == true) LoadFile(dlg.FileName);
    }

    private void Paste_Click(object sender, RoutedEventArgs e)
    {
        try
        {
            if (System.Windows.Clipboard.ContainsFileDropList())
            {
                var f = System.Windows.Clipboard.GetFileDropList().Cast<string>().FirstOrDefault(File.Exists);
                if (!string.IsNullOrEmpty(f)) { LoadFile(f); return; }
            }
            if (System.Windows.Clipboard.ContainsImage())
            {
                var img = System.Windows.Clipboard.GetImage();
                if (img is not null)
                {
                    var dir = Path.Combine(_configService.AppDataDir, "clipboard");
                    Directory.CreateDirectory(dir);
                    var path = Path.Combine(dir, $"extrak_{DateTime.Now:yyyyMMdd_HHmmss}.png");
                    using (var fs = new FileStream(path, FileMode.Create))
                    {
                        var enc = new PngBitmapEncoder();
                        enc.Frames.Add(BitmapFrame.Create(img));
                        enc.Save(fs);
                    }
                    LoadFile(path, "ocr");
                    _ = RunOcrInternalAsync(path, null);
                    return;
                }
            }
            if (System.Windows.Clipboard.ContainsText())
            {
                var txt = System.Windows.Clipboard.GetText();
                if (File.Exists(txt.Trim())) { LoadFile(txt.Trim()); return; }
                ChipAssets.IsChecked = true;
                _ = RunSmartDataOnTextAsync(txt);
            }
        }
        catch (Exception ex) { _setStatus(ex.Message); }
    }

    private void SnipOcr_Click(object sender, RoutedEventArgs e) => RunScreenSnip("ocr");
    private void SnipQr_Click(object sender, RoutedEventArgs e) => RunScreenSnip("qr");
    private void SnipColor_Click(object sender, RoutedEventArgs e) => RunScreenSnip("color");

    private void OutputDir_Click(object sender, RoutedEventArgs e)
    {
        using var dlg = new System.Windows.Forms.FolderBrowserDialog { Description = "Select Extrak output folder (Cancel to save beside source)" };
        if (dlg.ShowDialog() == System.Windows.Forms.DialogResult.OK && !string.IsNullOrWhiteSpace(dlg.SelectedPath))
        { _config.ExtrakSaveBesideSource = false; _config.ExtrakCustomOutputDir = dlg.SelectedPath; }
        else _config.ExtrakSaveBesideSource = true;
        _configService.Save(_config);
        SyncOutputDirLabel();
    }

    private void Panel_DragOver(object sender, System.Windows.DragEventArgs e)
    { e.Effects = e.Data.GetDataPresent(System.Windows.DataFormats.FileDrop) ? System.Windows.DragDropEffects.Copy : System.Windows.DragDropEffects.None; e.Handled = true; }

    private void Panel_Drop(object sender, System.Windows.DragEventArgs e)
    {
        if (e.Data.GetData(System.Windows.DataFormats.FileDrop) is string[] files && files.Length > 0)
            LoadFile(files[0]);
    }

    // --- OCR selection ---
    private void PdfPrev_Click(object sender, RoutedEventArgs e) { if (_pdfPage > 1) _ = LoadPdfPreviewAsync(_pdfPage - 1); }
    private void PdfNext_Click(object sender, RoutedEventArgs e) { if (_pdfPage < _pdfTotalPages) _ = LoadPdfPreviewAsync(_pdfPage + 1); }

    private Rect GetRenderedImageRect(System.Windows.Controls.Image img, FrameworkElement container)
    {
        if (img.Source is null || img.ActualWidth <= 0 || img.ActualHeight <= 0) return Rect.Empty;
        var pos = img.TranslatePoint(new System.Windows.Point(0, 0), container);
        return new Rect(pos.X, pos.Y, img.ActualWidth, img.ActualHeight);
    }

    private void Selection_MouseDown(object sender, MouseButtonEventArgs e)
    {
        if (OcrPreviewImage.Visibility != Visibility.Visible) return;
        _dragStart = e.GetPosition(OcrImageContainer);
        _isSelecting = true;
        OcrImageContainer.CaptureMouse();
        OcrSelectRect.Visibility = Visibility.Visible;
        Canvas.SetLeft(OcrSelectRect, _dragStart.X);
        Canvas.SetTop(OcrSelectRect, _dragStart.Y);
        OcrSelectRect.Width = 0;
        OcrSelectRect.Height = 0;
    }

    private void Selection_MouseMove(object sender, System.Windows.Input.MouseEventArgs e)
    {
        if (!_isSelecting) return;
        var pt = e.GetPosition(OcrImageContainer);
        double x = Math.Min(_dragStart.X, pt.X);
        double y = Math.Min(_dragStart.Y, pt.Y);
        double w = Math.Abs(pt.X - _dragStart.X);
        double h = Math.Abs(pt.Y - _dragStart.Y);
        Canvas.SetLeft(OcrSelectRect, x);
        Canvas.SetTop(OcrSelectRect, y);
        OcrSelectRect.Width = w;
        OcrSelectRect.Height = h;
    }

    private void Selection_MouseUp(object sender, MouseButtonEventArgs e)
    {
        if (!_isSelecting) return;
        _isSelecting = false;
        OcrImageContainer.ReleaseMouseCapture();

        var rect = new Rect(Canvas.GetLeft(OcrSelectRect), Canvas.GetTop(OcrSelectRect), OcrSelectRect.Width, OcrSelectRect.Height);
        var imgRect = GetRenderedImageRect(OcrPreviewImage, OcrImageContainer);
        if (rect.Width < 8 || rect.Height < 8 || imgRect.IsEmpty)
        {
            ClearSelection_Click(sender, e);
            return;
        }
        rect.Intersect(imgRect);
        if (rect.IsEmpty || rect.Width < 6 || rect.Height < 6)
        {
            ClearSelection_Click(sender, e);
            return;
        }

        _normCrop = new Rect(
            (rect.X - imgRect.X) / imgRect.Width,
            (rect.Y - imgRect.Y) / imgRect.Height,
            rect.Width / imgRect.Width,
            rect.Height / imgRect.Height);
        OcrSelectionHint.Text = $"Selected {Math.Round(_normCrop.Value.Width * 100)}% × {Math.Round(_normCrop.Value.Height * 100)}% area";
    }

    private void ClearSelection_Click(object sender, RoutedEventArgs e)
    {
        _normCrop = null;
        OcrSelectRect.Visibility = Visibility.Collapsed;
        OcrSelectionHint.Text = "Drag on image to select area (or run full)";
    }

    private async void RunOcr_Click(object sender, RoutedEventArgs e)
    {
        if (string.IsNullOrEmpty(_ocrSourcePath)) { _setStatus("Load an image/PDF or click Snip OCR first."); return; }
        await RunOcrInternalAsync(_ocrSourcePath, _normCrop);
    }

    private async Task RunOcrInternalAsync(string imgPath, Rect? crop)
    {
        try
        {
            _setStatus("Extrak: running local Windows OCR…");
            var text = await WinOcrService.RecognizeImageAsync(imgPath, crop);
            OcrResultBox.Text = string.IsNullOrWhiteSpace(text) ? "(No text detected)" : text;
            _setStatus($"Extrak: extracted {text.Length} character(s) locally.");
        }
        catch (Exception ex)
        {
            OcrResultBox.Text = $"OCR Error: {ex.Message}";
            _setStatus($"OCR failed: {ex.Message}");
        }
    }

    private async void FindSmartFromOcr_Click(object sender, RoutedEventArgs e) => await RunSmartDataOnTextAsync(OcrResultBox.Text);
    private void CopyOcrText_Click(object sender, RoutedEventArgs e) { if (!string.IsNullOrEmpty(OcrResultBox.Text)) { System.Windows.Clipboard.SetText(OcrResultBox.Text); _setStatus("OCR text copied."); } }

    private void SaveOcrText_Click(object sender, RoutedEventArgs e)
    {
        if (string.IsNullOrWhiteSpace(OcrResultBox.Text)) return;
        var dlg = new Microsoft.Win32.SaveFileDialog { Filter = "Text file (*.txt)|*.txt", FileName = "extracted_text.txt", InitialDirectory = ResolveOutDir() };
        if (dlg.ShowDialog() == true)
        {
            File.WriteAllText(dlg.FileName, OcrResultBox.Text, Encoding.UTF8);
            FileProcessed?.Invoke(dlg.FileName, "Extrak");
            _setStatus($"Saved {Path.GetFileName(dlg.FileName)}");
        }
    }

    // --- Colors & Palette ---
    private System.Windows.Media.Color? SampleColorAtImagePos(System.Windows.Point pt)
    {
        if (_colorBitmap is null || ColorPreviewImage.ActualWidth <= 0 || ColorPreviewImage.ActualHeight <= 0) return null;
        int px = Math.Clamp((int)Math.Floor(pt.X / ColorPreviewImage.ActualWidth * _colorBitmap.PixelWidth), 0, _colorBitmap.PixelWidth - 1);
        int py = Math.Clamp((int)Math.Floor(pt.Y / ColorPreviewImage.ActualHeight * _colorBitmap.PixelHeight), 0, _colorBitmap.PixelHeight - 1);
        var fmt = new FormatConvertedBitmap(_colorBitmap, PixelFormats.Bgra32, null, 0);
        var buf = new byte[4];
        fmt.CopyPixels(new Int32Rect(px, py, 1, 1), buf, 4, 0);
        return System.Windows.Media.Color.FromRgb(buf[2], buf[1], buf[0]);
    }

    private static (string Hex, string Rgb, string Hsl, string Cmyk) FormatColor(System.Windows.Media.Color c)
    {
        var hex = $"#{c.R:X2}{c.G:X2}{c.B:X2}";
        var rgb = $"rgb({c.R}, {c.G}, {c.B})";
        double rf = c.R / 255.0, gf = c.G / 255.0, bf = c.B / 255.0;
        double max = Math.Max(rf, Math.Max(gf, bf)), min = Math.Min(rf, Math.Min(gf, bf));
        double l = (max + min) / 2.0, s = 0, h = 0;
        if (Math.Abs(max - min) > 1e-6)
        {
            var d = max - min;
            s = l > 0.5 ? d / (2.0 - max - min) : d / (max + min);
            if (Math.Abs(max - rf) < 1e-6) h = (gf - bf) / d + (gf < bf ? 6 : 0);
            else if (Math.Abs(max - gf) < 1e-6) h = (bf - rf) / d + 2;
            else h = (rf - gf) / d + 4;
            h /= 6.0;
        }
        var hsl = $"hsl({Math.Round(h * 360)}, {Math.Round(s * 100)}%, {Math.Round(l * 100)}%)";
        double k = 1.0 - max;
        double cy = k >= 0.9999 ? 0 : (1 - rf - k) / (1 - k);
        double mg = k >= 0.9999 ? 0 : (1 - gf - k) / (1 - k);
        double yl = k >= 0.9999 ? 0 : (1 - bf - k) / (1 - k);
        var cmyk = $"cmyk({Math.Round(cy * 100)}%, {Math.Round(mg * 100)}%, {Math.Round(yl * 100)}%, {Math.Round(k * 100)}%)";
        return (hex, rgb, hsl, cmyk);
    }

    private void ColorImage_MouseMove(object sender, System.Windows.Input.MouseEventArgs e)
    {
        var c = SampleColorAtImagePos(e.GetPosition(ColorPreviewImage));
        if (c is null) return;
        HoverSwatch.Background = new SolidColorBrush(c.Value);
        var f = FormatColor(c.Value);
        HoverColorInfo.Text = $"{f.Hex}  ·  {f.Rgb}  ·  {f.Hsl}";
    }

    private void ColorImage_Click(object sender, MouseButtonEventArgs e)
    {
        var c = SampleColorAtImagePos(e.GetPosition(ColorPreviewImage));
        if (c is null) return;
        AddPickedColor(c.Value);
    }

    private void AddPickedColor(System.Windows.Media.Color c)
    {
        var f = FormatColor(c);
        try { System.Windows.Clipboard.SetText(f.Hex); } catch { }
        SelectedColorDetail.Text = $"Copied {f.Hex}\nRGB:  {f.Rgb}\nHSL:  {f.Hsl}\nCMYK: {f.Cmyk}";
        if (!_pickedHexes.Contains(f.Hex))
        {
            _pickedHexes.Insert(0, f.Hex);
            if (_pickedHexes.Count > 16) _pickedHexes.RemoveAt(_pickedHexes.Count - 1);
            PickedSwatchesPanel.Children.Insert(0, BuildSwatchCard(f.Hex, f.Rgb, f.Hsl, f.Cmyk, null));
        }
        _setStatus($"Picked {f.Hex} (copied)");
    }

    private UIElement BuildSwatchCard(string hex, string rgb, string hsl, string cmyk, string? pctLabel)
    {
        var col = (System.Windows.Media.Color)System.Windows.Media.ColorConverter.ConvertFromString(hex);
        var stack = new StackPanel { Width = 78 };
        stack.Children.Add(new Border { Height = 36, Background = new SolidColorBrush(col), BorderBrush = (System.Windows.Media.Brush)FindResource("BevelOuterDarkBrush"), BorderThickness = new Thickness(1) });
        stack.Children.Add(new TextBlock { Text = hex, FontFamily = (System.Windows.Media.FontFamily)FindResource("MonoFontFamily"), FontSize = 10, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 2, 0, 0), HorizontalAlignment = System.Windows.HorizontalAlignment.Center });
        if (!string.IsNullOrEmpty(pctLabel))
            stack.Children.Add(new TextBlock { Text = pctLabel, FontSize = 9, Foreground = (System.Windows.Media.Brush)FindResource("InkMutedBrush"), HorizontalAlignment = System.Windows.HorizontalAlignment.Center });

        var btn = new System.Windows.Controls.Button
        {
            Style = (Style)FindResource("RetroRowActionButton"),
            Content = stack,
            Padding = new Thickness(3),
            Margin = new Thickness(0, 0, 5, 5),
            ToolTip = $"{hex}\n{rgb}\n{hsl}\n{cmyk}"
        };
        btn.Click += (_, _) =>
        {
            System.Windows.Clipboard.SetText(hex);
            SelectedColorDetail.Text = $"Copied {hex}\nRGB:  {rgb}\nHSL:  {hsl}\nCMYK: {cmyk}";
            _setStatus($"Copied {hex}");
        };
        return btn;
    }

    private async void ExtractPalette_Click(object sender, RoutedEventArgs e) => await RunPaletteAsync(saveSwatch: false);
    private async void SavePalettePng_Click(object sender, RoutedEventArgs e) => await RunPaletteAsync(saveSwatch: true);

    private async Task RunPaletteAsync(bool saveSwatch)
    {
        if (string.IsNullOrEmpty(_currentPath)) { _setStatus("Load an image or PDF first."); return; }
        var opts = JsonSerializer.Serialize(new
        {
            op = "palette",
            count = int.TryParse(TagOf(PaletteCountCombo, "6"), out var n) ? n : 6,
            page = _pdfPage,
            save_swatch = saveSwatch
        });
        try
        {
            _setStatus("Extrak: extracting color palette…");
            var doc = await _bridge.RunSingleAsync(["--cmd", "extrak-run", "--src", _currentPath, "--out-dir", ResolveOutDir(), "--options", opts]);
            if (doc is null) return;
            using (doc)
            {
                var r = doc.RootElement;
                if (r.GetProperty("event").GetString() == "error") { _setStatus(r.GetProperty("error").GetString() ?? "Palette failed."); return; }
                _lastCssPalette = r.GetProperty("css_vars").GetString() ?? "";
                _lastJsonPalette = r.GetProperty("json_palette").GetString() ?? "";
                PaletteSwatchesPanel.Children.Clear();
                foreach (var c in r.GetProperty("colors").EnumerateArray())
                {
                    var card = BuildSwatchCard(
                        c.GetProperty("hex").GetString() ?? "#000000",
                        c.GetProperty("rgb").GetString() ?? "",
                        c.GetProperty("hsl").GetString() ?? "",
                        c.GetProperty("cmyk").GetString() ?? "",
                        $"{c.GetProperty("pct").GetDouble():0.0}%");
                    PaletteSwatchesPanel.Children.Add(card);
                }
                var outPath = r.TryGetProperty("output_path", out var op) ? op.GetString() : "";
                if (!string.IsNullOrEmpty(outPath))
                {
                    _lastOutputFolderOrFile = outPath!;
                    FileProcessed?.Invoke(outPath!, "Extrak");
                    _setStatus($"Saved palette swatch card: {Path.GetFileName(outPath)}");
                }
                else _setStatus($"Extracted {PaletteSwatchesPanel.Children.Count} dominant colors.");
            }
        }
        catch (Exception ex) { _setStatus($"Palette error: {ex.Message}"); }
    }

    private void CopyCssPalette_Click(object sender, RoutedEventArgs e) { if (!string.IsNullOrEmpty(_lastCssPalette)) { System.Windows.Clipboard.SetText(_lastCssPalette); _setStatus("CSS variables copied."); } }
    private void CopyJsonPalette_Click(object sender, RoutedEventArgs e) { if (!string.IsNullOrEmpty(_lastJsonPalette)) { System.Windows.Clipboard.SetText(_lastJsonPalette); _setStatus("JSON palette copied."); } }

    // --- Signature Extractor ---
    private void SigSensitivity_Changed(object sender, RoutedPropertyChangedEventArgs<double> e)
    {
        if (SigSensitivityLabel is not null) SigSensitivityLabel.Text = $"{Math.Round(e.NewValue)}";
    }

    private async void ExtractSignature_Click(object sender, RoutedEventArgs e)
    {
        if (string.IsNullOrEmpty(_currentPath)) { _setStatus("Load a signature/stamp image first."); return; }
        var opts = JsonSerializer.Serialize(new
        {
            op = "signature",
            ink_color = TagOf(SigInkCombo, "black"),
            sensitivity = Math.Round(SigSensitivitySlider.Value),
            auto_crop = SigAutoCropCheck.IsChecked == true,
            page = _pdfPage
        });
        try
        {
            _setStatus("Extrak: extracting signature…");
            var doc = await _bridge.RunSingleAsync(["--cmd", "extrak-run", "--src", _currentPath, "--out-dir", ResolveOutDir(), "--options", opts]);
            if (doc is null) return;
            using (doc)
            {
                var r = doc.RootElement;
                if (r.GetProperty("event").GetString() == "error") { _setStatus(r.GetProperty("error").GetString() ?? "Signature failed."); return; }
                _lastSigOutput = r.GetProperty("output_path").GetString() ?? "";
                if (File.Exists(_lastSigOutput))
                {
                    var bmp = new BitmapImage();
                    bmp.BeginInit();
                    bmp.CacheOption = BitmapCacheOption.OnLoad;
                    bmp.UriSource = new Uri(_lastSigOutput);
                    bmp.EndInit();
                    bmp.Freeze();
                    SigOutImage.Source = bmp;
                    SigOutImage.Visibility = Visibility.Visible;
                    SigOutPlaceholder.Visibility = Visibility.Collapsed;
                    SigCopyBtn.IsEnabled = SigOpenBtn.IsEnabled = SigFolderBtn.IsEnabled = true;
                    SigStampPdfBtn.IsEnabled = SigStampImgBtn.IsEnabled = SigSaveLibBtn.IsEnabled = true;
                    if (!string.IsNullOrEmpty(_returnEditTarget)) SigReturnUseBtn.IsEnabled = true;
                    FileProcessed?.Invoke(_lastSigOutput, "Extrak");
                    _setStatus($"Signature saved: {Path.GetFileName(_lastSigOutput)} ({r.GetProperty("width").GetInt32()}×{r.GetProperty("height").GetInt32()}) — ready to stamp in Edit.");
                }
            }
        }
        catch (Exception ex) { _setStatus($"Signature error: {ex.Message}"); }
    }

    private void CopySigPng_Click(object sender, RoutedEventArgs e)
    {
        if (!File.Exists(_lastSigOutput)) return;
        var bmp = new BitmapImage(new Uri(_lastSigOutput));
        System.Windows.Clipboard.SetImage(bmp);
        _setStatus("Signature image copied to clipboard.");
    }
    private void OpenSig_Click(object sender, RoutedEventArgs e) { if (File.Exists(_lastSigOutput)) Process.Start(new ProcessStartInfo(_lastSigOutput) { UseShellExecute = true }); }
    private void RevealSig_Click(object sender, RoutedEventArgs e) { if (File.Exists(_lastSigOutput)) Process.Start("explorer.exe", $"/select,\"{_lastSigOutput}\""); }

    private void SaveSigToLibrary_Click(object sender, RoutedEventArgs e)
    {
        if (!File.Exists(_lastSigOutput)) return;
        var libDir = Path.Combine(_configService.AppDataDir, "signatures");
        Directory.CreateDirectory(libDir);
        var baseName = Path.GetFileNameWithoutExtension(_lastSigOutput);
        var dest = Path.Combine(libDir, $"{baseName}.png");
        var n = 2;
        while (File.Exists(dest)) { dest = Path.Combine(libDir, $"{baseName}_{n}.png"); n++; }
        File.Copy(_lastSigOutput, dest);
        _setStatus($"Saved to My Signatures library: {Path.GetFileName(dest)}");
    }

    private void StampSigOnPdf_Click(object sender, RoutedEventArgs e)
    {
        if (!File.Exists(_lastSigOutput)) return;
        SaveSigCopySilently();
        SigReturnBanner.Visibility = Visibility.Collapsed;
        _returnEditTarget = "";
        StampInEditRequested?.Invoke(_lastSigOutput, "pdf");
    }

    private void StampSigOnImage_Click(object sender, RoutedEventArgs e)
    {
        if (!File.Exists(_lastSigOutput)) return;
        SaveSigCopySilently();
        SigReturnBanner.Visibility = Visibility.Collapsed;
        _returnEditTarget = "";
        StampInEditRequested?.Invoke(_lastSigOutput, "image");
    }

    private void UseSigInEditReturn_Click(object sender, RoutedEventArgs e)
    {
        if (!File.Exists(_lastSigOutput)) return;
        SaveSigCopySilently();
        SigReturnBanner.Visibility = Visibility.Collapsed;
        _returnEditTarget = "";
        StampInEditRequested?.Invoke(_lastSigOutput, "return");
    }

    private void CancelReturnToEdit_Click(object sender, RoutedEventArgs e)
    {
        SigReturnBanner.Visibility = Visibility.Collapsed;
        _returnEditTarget = "";
    }

    private void SaveSigCopySilently()
    {
        try
        {
            var libDir = Path.Combine(_configService.AppDataDir, "signatures");
            Directory.CreateDirectory(libDir);
            var dest = Path.Combine(libDir, Path.GetFileName(_lastSigOutput));
            if (!File.Exists(dest)) File.Copy(_lastSigOutput, dest);
        }
        catch { }
    }

    // --- QR & Barcode ---
    private async void ScanQr_Click(object sender, RoutedEventArgs e)
    {
        if (string.IsNullOrEmpty(_currentPath)) { _setStatus("Load an image/PDF or click Snip QR."); return; }
        await ScanQrInternalAsync(_currentPath);
    }

    private async Task ScanQrInternalAsync(string path)
    {
        try
        {
            _setStatus("Extrak: scanning QR & barcodes…");
            var doc = await _bridge.RunSingleAsync(["--cmd", "extrak-run", "--src", path, "--out-dir", ResolveOutDir(), "--options", "{\"op\":\"qr\"}"]);
            if (doc is null) return;
            using (doc)
            {
                var r = doc.RootElement;
                if (r.GetProperty("event").GetString() == "error") { _setStatus(r.GetProperty("error").GetString() ?? "QR scan failed."); return; }
                _qrResults.Clear();
                foreach (var c in r.GetProperty("codes").EnumerateArray())
                {
                    _qrResults.Add(new QrResultItem
                    {
                        Format = c.GetProperty("format").GetString() ?? "CODE",
                        Kind = c.GetProperty("kind").GetString() ?? "text",
                        Text = c.GetProperty("text").GetString() ?? "",
                        Summary = c.GetProperty("summary").GetString() ?? ""
                    });
                }
                _setStatus(_qrResults.Count > 0 ? $"Decoded {_qrResults.Count} code(s)." : "No QR codes or barcodes found.");
            }
        }
        catch (Exception ex) { _setStatus($"QR error: {ex.Message}"); }
    }

    private void CopyQrText_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: string t }) { System.Windows.Clipboard.SetText(t); _setStatus("QR text copied."); } }
    private void RestyleQrInKyuer_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: string t } && !string.IsNullOrEmpty(t)) SendQrToKyuerRequested?.Invoke(t); }
    private void OpenQrUrl_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: string t } && !string.IsNullOrEmpty(t)) Process.Start(new ProcessStartInfo(t) { UseShellExecute = true }); }

    // --- Audio/Video -> Text (Faster-Whisper) ---
    private void WhisperOptions_Changed(object sender, SelectionChangedEventArgs e)
    {
        if (_loading || WhisperModelCombo is null || WhisperLangCombo is null) return;
        _config.ExtrakWhisperModel = TagOf(WhisperModelCombo, "base");
        _config.ExtrakWhisperLang = TagOf(WhisperLangCombo, "auto");
        _configService.Save(_config);
    }

    private void BrowseMedia_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new Microsoft.Win32.OpenFileDialog { Title = "Select video or audio to transcribe", Filter = "Media|*.mp4;*.mkv;*.mov;*.avi;*.webm;*.mp3;*.wav;*.m4a;*.flac;*.ogg;*.opus;*.aac;*.wma|All files|*.*" };
        if (dlg.ShowDialog() == true) LoadFile(dlg.FileName, "transcribe");
    }

    private async void Transcribe_Click(object sender, RoutedEventArgs e)
    {
        if (string.IsNullOrEmpty(_currentPath)) { _setStatus("Load a video or audio file first."); return; }
        _activeCts?.Cancel();
        _activeCts = new CancellationTokenSource();
        TranscribeBtn.IsEnabled = false;
        TranscribeCancelBtn.IsEnabled = true;
        TranscribeProgress.Value = 3;
        TranscribeStageText.Text = "Starting transcription…";

        var opts = JsonSerializer.Serialize(new
        {
            model = TagOf(WhisperModelCombo, "base"),
            language = TagOf(WhisperLangCombo, "auto"),
            output_format = TagOf(WhisperFormatCombo, "all")
        });

        try
        {
            await _bridge.StreamAsync(
                ["--cmd", "extrak-transcribe", "--src", _currentPath, "--out-dir", ResolveOutDir(), "--options", opts],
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
                                TranscribeProgress.Value = r.GetProperty("progress").GetDouble();
                                TranscribeStageText.Text = $"{Math.Round(TranscribeProgress.Value)}% · {r.GetProperty("stage").GetString()}";
                            }
                            else if (ev == "done")
                            {
                                TranscribeProgress.Value = 100;
                                _trPlain = r.GetProperty("plain_text").GetString() ?? "";
                                _trTimestamped = r.GetProperty("timestamped_text").GetString() ?? "";
                                _trSrt = r.GetProperty("srt_text").GetString() ?? "";
                                _trVtt = r.GetProperty("vtt_text").GetString() ?? "";
                                _lastOutputFolderOrFile = r.GetProperty("output_path").GetString() ?? "";
                                TrOpenFileBtn.IsEnabled = !string.IsNullOrEmpty(_lastOutputFolderOrFile);
                                SyncTranscriptView();
                                var lang = r.GetProperty("language").GetString();
                                var segs = r.GetProperty("segment_count").GetInt32();
                                TranscribeStageText.Text = $"Done · lang={lang} · {segs} segment(s)";
                                if (!string.IsNullOrEmpty(_lastOutputFolderOrFile))
                                    FileProcessed?.Invoke(_lastOutputFolderOrFile, "Extrak");
                                _setStatus($"Transcribed ({lang}, {segs} segments).");
                            }
                            else if (ev == "error")
                            {
                                TranscribeStageText.Text = $"Error: {r.GetProperty("error").GetString()}";
                                _setStatus(TranscribeStageText.Text);
                            }
                        });
                    }
                }, _activeCts.Token);
        }
        catch (OperationCanceledException) { TranscribeStageText.Text = "Cancelled"; }
        catch (Exception ex) { TranscribeStageText.Text = ex.Message; }
        finally
        {
            TranscribeBtn.IsEnabled = true;
            TranscribeCancelBtn.IsEnabled = false;
        }
    }

    private void TrView_Checked(object sender, RoutedEventArgs e) => SyncTranscriptView();
    private void SyncTranscriptView()
    {
        if (TranscriptBox is null || TrViewPlain is null) return;
        TranscriptBox.Text = TrViewSrt.IsChecked == true ? _trSrt
            : TrViewVtt.IsChecked == true ? _trVtt
            : TrViewTs.IsChecked == true ? _trTimestamped
            : _trPlain;
    }

    private async void FindSmartFromTranscript_Click(object sender, RoutedEventArgs e) => await RunSmartDataOnTextAsync(TranscriptBox.Text);
    private void CopyTranscript_Click(object sender, RoutedEventArgs e) { if (!string.IsNullOrEmpty(TranscriptBox.Text)) { System.Windows.Clipboard.SetText(TranscriptBox.Text); _setStatus("Transcript copied."); } }
    private void CancelJob_Click(object sender, RoutedEventArgs e) => _activeCts?.Cancel();

    // --- Assets, Video, Metadata & Smart Data ---
    private async void ExtractAssets_Click(object sender, RoutedEventArgs e)
    {
        if (string.IsNullOrEmpty(_currentPath)) { _setStatus("Load a PDF, Office, or text file first."); return; }
        var opts = JsonSerializer.Serialize(new
        {
            op = "doc_assets",
            extract_images = AstImagesCheck.IsChecked == true,
            extract_tables = AstTablesCheck.IsChecked == true,
            extract_text = AstTextCheck.IsChecked == true,
            extract_links = AstLinksCheck.IsChecked == true
        });
        try
        {
            _setStatus("Extrak: extracting document assets…");
            var doc = await _bridge.RunSingleAsync(["--cmd", "extrak-run", "--src", _currentPath, "--out-dir", ResolveOutDir(), "--options", opts]);
            if (doc is null) return;
            using (doc)
            {
                var r = doc.RootElement;
                if (r.GetProperty("event").GetString() == "error") { AssetsResultBox.Text = r.GetProperty("error").GetString() ?? "Failed."; return; }
                _lastOutputFolderOrFile = r.GetProperty("output_dir").GetString() ?? "";
                AssetsOpenBtn.IsEnabled = Directory.Exists(_lastOutputFolderOrFile);
                var ic = r.GetProperty("image_count").GetInt32();
                var tc = r.GetProperty("table_count").GetInt32();
                var lc = r.GetProperty("link_count").GetInt32();
                var fc = r.GetProperty("font_count").GetInt32();
                AssetsSummaryLabel.Text = $"Extracted: {ic} image(s), {tc} table(s), {lc} link(s), {fc} font(s)";

                var sb = new StringBuilder();
                sb.AppendLine($"Output folder: {_lastOutputFolderOrFile}");
                sb.AppendLine($"Images: {ic} | Tables (CSV): {tc} | Links: {lc} | Fonts: {fc}");
                if (lc > 0)
                {
                    sb.AppendLine("\n=== Links ===");
                    foreach (var l in r.GetProperty("links").EnumerateArray()) sb.AppendLine(l.GetString());
                }
                if (fc > 0)
                {
                    sb.AppendLine("\n=== Fonts ===");
                    foreach (var f in r.GetProperty("fonts").EnumerateArray()) sb.AppendLine(f.GetString());
                }
                var txt = r.GetProperty("text").GetString() ?? "";
                if (!string.IsNullOrWhiteSpace(txt))
                {
                    sb.AppendLine("\n=== Text Preview ===");
                    sb.AppendLine(txt);
                }
                AssetsResultBox.Text = sb.ToString().Trim();
                _setStatus(AssetsSummaryLabel.Text);
            }
        }
        catch (Exception ex) { AssetsResultBox.Text = ex.Message; }
    }

    private async void ExtractMetadata_Click(object sender, RoutedEventArgs e)
    {
        if (string.IsNullOrEmpty(_currentPath)) { _setStatus("Load any file first."); return; }
        try
        {
            _setStatus("Extrak: reading metadata & hashes…");
            var doc = await _bridge.RunSingleAsync(["--cmd", "extrak-run", "--src", _currentPath, "--out-dir", ResolveOutDir(), "--options", "{\"op\":\"metadata\"}"]);
            if (doc is null) return;
            using (doc)
            {
                var r = doc.RootElement;
                if (r.GetProperty("event").GetString() == "error") { AssetsResultBox.Text = r.GetProperty("error").GetString() ?? "Failed."; return; }
                AssetsSummaryLabel.Text = $"Metadata & Hashes: {Path.GetFileName(_currentPath)}";
                AssetsResultBox.Text = r.GetProperty("report_text").GetString() ?? "";
                _setStatus("Metadata & SHA-256 ready.");
            }
        }
        catch (Exception ex) { AssetsResultBox.Text = ex.Message; }
    }

    private async void ExtractSmartData_Click(object sender, RoutedEventArgs e)
    {
        if (string.IsNullOrEmpty(_currentPath)) { _setStatus("Load a file or paste text first."); return; }
        try
        {
            _setStatus("Extrak: scanning emails, URLs, phones, dates…");
            var doc = await _bridge.RunSingleAsync(["--cmd", "extrak-run", "--src", _currentPath, "--options", "{\"op\":\"smart_data\"}"]);
            if (doc is null) return;
            using (doc)
            {
                var r = doc.RootElement;
                if (r.GetProperty("event").GetString() == "error") { AssetsResultBox.Text = r.GetProperty("error").GetString() ?? "Failed."; return; }
                AssetsSummaryLabel.Text = $"Found {r.GetProperty("total_count").GetInt32()} structured item(s)";
                AssetsResultBox.Text = r.GetProperty("summary_text").GetString() ?? "";
                _setStatus(AssetsSummaryLabel.Text);
            }
        }
        catch (Exception ex) { AssetsResultBox.Text = ex.Message; }
    }

    private async Task RunSmartDataOnTextAsync(string text)
    {
        if (string.IsNullOrWhiteSpace(text)) return;
        ChipAssets.IsChecked = true;
        var b64 = Convert.ToBase64String(Encoding.UTF8.GetBytes(text));
        var doc = await _bridge.RunSingleAsync(["--cmd", "extrak-run", "--text-b64", b64, "--options", "{\"op\":\"smart_data\"}"]);
        if (doc is null) return;
        using (doc)
        {
            var r = doc.RootElement;
            AssetsSummaryLabel.Text = $"Found {r.GetProperty("total_count").GetInt32()} item(s) in text";
            AssetsResultBox.Text = r.GetProperty("summary_text").GetString() ?? "";
        }
    }

    private async void GrabFrame_Click(object sender, RoutedEventArgs e) => await RunVideoExtractAsync("frame_at");
    private async void GrabKeyframes_Click(object sender, RoutedEventArgs e) => await RunVideoExtractAsync("keyframes");
    private async void RipSubs_Click(object sender, RoutedEventArgs e) => await RunVideoExtractAsync("subtitles");

    private async Task RunVideoExtractAsync(string mode)
    {
        if (string.IsNullOrEmpty(_currentPath)) { _setStatus("Load a video file first."); return; }
        var opts = JsonSerializer.Serialize(new { op = "video_extract", mode, timestamp = FrameTimeBox.Text.Trim() });
        try
        {
            _setStatus($"Extrak: running {mode}…");
            var doc = await _bridge.RunSingleAsync(["--cmd", "extrak-run", "--src", _currentPath, "--out-dir", ResolveOutDir(), "--options", opts]);
            if (doc is null) return;
            using (doc)
            {
                var r = doc.RootElement;
                if (r.GetProperty("event").GetString() == "error") { AssetsResultBox.Text = r.GetProperty("error").GetString() ?? "Failed."; return; }
                var summary = r.GetProperty("summary").GetString() ?? "Done";
                AssetsSummaryLabel.Text = summary;
                var sb = new StringBuilder(summary);
                sb.AppendLine();
                foreach (var f in r.GetProperty("files").EnumerateArray()) sb.AppendLine(f.GetString());
                AssetsResultBox.Text = sb.ToString().Trim();
                var outPath = r.TryGetProperty("output_path", out var op) ? op.GetString() : "";
                _lastOutputFolderOrFile = !string.IsNullOrEmpty(outPath) ? outPath! : (r.TryGetProperty("output_dir", out var od) ? od.GetString() ?? "" : "");
                AssetsOpenBtn.IsEnabled = !string.IsNullOrEmpty(_lastOutputFolderOrFile);
                if (!string.IsNullOrEmpty(outPath) && File.Exists(outPath)) FileProcessed?.Invoke(outPath, "Extrak");
                _setStatus(summary);
            }
        }
        catch (Exception ex) { AssetsResultBox.Text = ex.Message; }
    }

    private void CopyAssets_Click(object sender, RoutedEventArgs e) { if (!string.IsNullOrEmpty(AssetsResultBox.Text)) { System.Windows.Clipboard.SetText(AssetsResultBox.Text); _setStatus("Report copied."); } }

    private void OpenLastOutput_Click(object sender, RoutedEventArgs e)
    {
        if (File.Exists(_lastOutputFolderOrFile)) Process.Start("explorer.exe", $"/select,\"{_lastOutputFolderOrFile}\"");
        else if (Directory.Exists(_lastOutputFolderOrFile)) Process.Start("explorer.exe", $"\"{_lastOutputFolderOrFile}\"");
    }
}
