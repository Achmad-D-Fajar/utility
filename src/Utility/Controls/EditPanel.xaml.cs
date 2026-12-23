using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using Utility.Services;

namespace Utility.Controls;

public partial class EditPanel : System.Windows.Controls.UserControl
{
    private readonly UtilityConfigService _configService;
    private readonly UtilityConfig _config;
    private readonly PythonBridge _bridge;
    private readonly Action<string> _setStatus;
    private readonly DispatcherTimer _timer;

    private bool _loading = true;
    private string _currentPath = "";
    private string _category = "";
    private double _mediaDuration;
    private bool _isPlaying;
    private bool _isSeeking;
    private bool _updatingSlider;
    private string _lastOutputPath = "";
    private string _chopInMark = "";
    private string[] _extraPaths = [];
    private int _pdfPage = 1;
    private int _pdfPageCount = 1;
    private string _timelineDrag = ""; // "", "in", "out", "seek"
    private bool _imgDragging;
    private System.Windows.Point _imgDragStart;
    private bool _slateMode;
    private string _slateMediaPath = "";
    private string _slateAudioPath = "";
    private CancellationTokenSource? _cts;

    public event Action<string, string>? FileProcessed;
    public event Action<string>? RequestSignatureFromExtrak;

    public string CurrentFileCategory => _category;
    public string CurrentFilePath => _currentPath;

    public EditPanel(UtilityConfigService configService, UtilityConfig config, PythonBridge bridge, Action<string> setStatus)
    {
        _configService = configService;
        _config = config;
        _bridge = bridge;
        _setStatus = setStatus;
        _timer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(150) };
        _timer.Tick += Timer_Tick;
        InitializeComponent();

        _loading = false;
        SyncOutputDirLabel();
    }

    public void SyncOutputDirLabel()
    {
        if (OutputDirLabel is null || _config is null) return;
        if (_config.EditSaveBesideSource || string.IsNullOrWhiteSpace(_config.EditCustomOutputDir))
            OutputDirLabel.Text = "Beside source";
        else
            OutputDirLabel.Text = Path.GetFileName(_config.EditCustomOutputDir.TrimEnd('\\', '/'));
    }

    public void ApplyPreset(string? op)
    {
        if (string.Equals(op, "slate", StringComparison.OrdinalIgnoreCase))
        {
            OpenSlateMode(null, null);
            return;
        }
        if (string.IsNullOrWhiteSpace(op) || op == "auto" || OpCombo.Items.Count == 0) return;
        SelectByTag(OpCombo, op);
        UpdateOptionPanels();
    }

    public void OpenSlateMode(string? mediaPath = null, string? preset = null)
    {
        StopPlayer();
        _slateMode = true;
        _category = "slate";
        NoFileControlsHint.Visibility = Visibility.Collapsed;
        ResultBox.Visibility = Visibility.Collapsed;
        ErrorBox.Visibility = Visibility.Collapsed;
        EmptyState.Visibility = Visibility.Collapsed;
        MediaPreviewPanel.Visibility = Visibility.Collapsed;
        ImagePreviewPanel.Visibility = Visibility.Collapsed;
        PdfPreviewPanel.Visibility = Visibility.Collapsed;
        TextEditorPanel.Visibility = Visibility.Collapsed;
        SlatePreviewPanel.Visibility = Visibility.Visible;

        _loading = true;
        OpCombo.Items.Clear();
        OpCombo.Items.Add(new ComboBoxItem { Content = "Custom Color & Size Slate", Tag = "slate" });
        OpCombo.SelectedIndex = 0;
        if (preset == "pas3x4")
        {
            SelectByTag(SlatePresetCombo, "354x472");
            SlateWBox.Text = "354"; SlateHBox.Text = "472";
            SlateColorBox.Text = "#DB1514";
            SelectByTag(SlateFitCombo, "cover");
            SelectByTag(SlateOutputCombo, "jpg");
        }
        _loading = false;

        if (!string.IsNullOrWhiteSpace(mediaPath) && File.Exists(mediaPath))
        {
            _slateMediaPath = mediaPath;
            _currentPath = mediaPath;
            SlateMediaBox.Text = Path.GetFileName(mediaPath);
        }

        FileBadge.Visibility = Visibility.Visible;
        FileBadgeText.Text = "SLATE";
        FileMetaText.Text = string.IsNullOrEmpty(_slateMediaPath) ? "Custom Color & Size Canvas" : $"Slate · {Path.GetFileName(_slateMediaPath)}";
        ApplyBtn.Visibility = Visibility.Visible;
        ApplyBtn.IsEnabled = true;
        UpdateOptionPanels();
        UpdateSlatePreview();
    }

    public void ApplyExtractedSignature(string sigPath, string? targetKind = null)
    {
        if (!File.Exists(sigPath)) return;
        _extraPaths = [sigPath];
        RefreshMySignatures();
        var fname = Path.GetFileName(sigPath);
        if (_category == "pdf" || targetKind == "pdf")
        {
            if (PdfSigPathBox is not null) PdfSigPathBox.Text = fname;
            SelectByTag(OpCombo, "stamp_sig");
            UpdateOptionPanels();
            UpdatePdfSigMarker();
        }
        else if (_category == "image" || targetKind == "image")
        {
            if (ImgOvBox is not null) ImgOvBox.Text = fname;
            SelectByTag(OpCombo, "overlay");
            UpdateOptionPanels();
        }
        _setStatus($"Signature ready to stamp: {fname}");
    }

    private void RefreshMySignatures()
    {
        if (MySigsCombo is null) return;
        var libDir = Path.Combine(_configService.AppDataDir, "signatures");
        _loading = true;
        MySigsCombo.Items.Clear();
        MySigsCombo.Items.Add(new ComboBoxItem { Content = "— Saved signatures —", Tag = "" });
        if (Directory.Exists(libDir))
        {
            foreach (var f in Directory.GetFiles(libDir, "*.png").OrderByDescending(File.GetLastWriteTimeUtc))
                MySigsCombo.Items.Add(new ComboBoxItem { Content = Path.GetFileName(f), Tag = f });
        }
        MySigsCombo.SelectedIndex = 0;
        _loading = false;
    }

    public void CancelAll()
    {
        _cts?.Cancel();
        StopPlayer();
    }

    public async void LoadFile(string path, string? preferredOp = null)
    {
        if (!File.Exists(path)) return;
        StopPlayer();
        _currentPath = path;
        _extraPaths = [];
        _lastOutputPath = "";
        _chopInMark = "";
        ChopPendingText.Text = "";
        ExtraMediaBox.Text = "";
        AudExtraBox.Text = "";
        ImgOvBox.Text = "";
        PdfInsertBox.Text = "";
        SubFileBox.Text = "";
        PdfSigPathBox.Text = "";
        PdfSigMarker.Visibility = Visibility.Collapsed;
        ImgCensorRect.Visibility = Visibility.Collapsed;
        RefreshMySignatures();
        ResultBox.Visibility = Visibility.Collapsed;
        ErrorBox.Visibility = Visibility.Collapsed;
        ChainEditBtn.IsEnabled = false;
        OpenOutBtn.IsEnabled = false;
        RevealOutBtn.IsEnabled = false;

        try
        {
            var doc = await _bridge.RunSingleAsync(["--cmd", "edit-probe", "--src", path]);
            if (doc is null) return;
            using (doc)
            {
                var r = doc.RootElement;
                if (r.GetProperty("event").GetString() == "error")
                {
                    ShowError(r.GetProperty("error").GetString() ?? "Could not inspect file.");
                    return;
                }
                var d = r.GetProperty("data");
                _category = d.GetProperty("category").GetString() ?? "other";
                var name = d.GetProperty("name").GetString() ?? Path.GetFileName(path);
                var sz = d.GetProperty("size_bytes").GetInt64();
                _mediaDuration = d.TryGetProperty("duration", out var durEl) ? durEl.GetDouble() : 0;

                FileBadge.Visibility = Visibility.Visible;
                FileBadgeText.Text = _category.ToUpperInvariant();
                var metaParts = new List<string> { name, FormatBytes(sz) };
                if (d.TryGetProperty("width", out var wEl) && d.TryGetProperty("height", out var hEl) && wEl.GetInt32() > 0)
                    metaParts.Add($"{wEl.GetInt32()}×{hEl.GetInt32()}");
                if (_mediaDuration > 0)
                    metaParts.Add(FormatTime(_mediaDuration));
                if (d.TryGetProperty("page_count", out var pcEl))
                {
                    _pdfPageCount = Math.Max(1, pcEl.GetInt32());
                    metaParts.Add($"{_pdfPageCount} pages");
                }
                FileMetaText.Text = string.Join(" · ", metaParts);

                PopulateOperations(_category, preferredOp);
                SetupPreviewForCategory(path, _category);
                ApplyBtn.IsEnabled = _category is "video" or "audio" or "image" or "pdf";
                ApplyBtn.Visibility = _category == "text" ? Visibility.Collapsed : Visibility.Visible;
                NoFileControlsHint.Visibility = Visibility.Collapsed;
                _setStatus($"Edit: loaded {name} ({_category})");
            }
        }
        catch (Exception ex) { ShowError(ex.Message); }
    }

    private void PopulateOperations(string cat, string? preferred)
    {
        _loading = true;
        OpCombo.Items.Clear();
        (string Label, string Tag)[] ops = cat switch
        {
            "video" =>
            [
                ("Trim / Snip", "trim"),
                ("Split Video", "split"),
                ("Chop / Remove Sections", "chop"),
                ("Remove Silence (Auto)", "remove_silence"),
                ("Speed Up / Slow Down", "speed"),
                ("Reframe / Crop / Rotate", "reframe"),
                ("Add Media / Audio / Overlay", "add_media"),
                ("Blur / Pixelate Censor", "censor"),
                ("Burn-In Subtitles (.srt)", "subtitles"),
                ("Volume / Mute / Fade", "volume"),
                ("Extract Snapshot (PNG)", "snapshot"),
                ("Export Clip as GIF", "gif"),
                ("Place on Custom Slate", "slate")
            ],
            "audio" =>
            [
                ("Trim / Snip", "trim"),
                ("Split Audio", "split"),
                ("Chop / Remove Sections", "chop"),
                ("Remove Silence (Auto)", "remove_silence"),
                ("Speed Up / Slow Down", "speed"),
                ("Volume / Normalize / Fade", "volume"),
                ("Join / Mix Audio", "join_mix"),
                ("Place on Custom Slate (MP4)", "slate")
            ],
            "image" =>
            [
                ("Crop", "crop"),
                ("Resize", "resize"),
                ("Rotate / Flip", "rotate_flip"),
                ("Adjust Tone / Filter", "adjust"),
                ("Blur / Pixelate Censor", "censor"),
                ("Watermark / Signature Overlay", "overlay"),
                ("Place on Custom Slate (Pas Foto)", "slate")
            ],
            "pdf" =>
            [
                ("Sign / Stamp Signature", "stamp_sig"),
                ("Extract Pages", "extract"),
                ("Delete Pages", "delete"),
                ("Split PDF", "split"),
                ("Rotate Pages", "rotate"),
                ("Reorder Pages", "reorder"),
                ("Insert Another PDF", "insert"),
                ("Watermark / Page Numbers", "watermark"),
                ("Lock / Unlock Password", "protect"),
                ("Place on Custom Slate", "slate")
            ],
            _ => [("Inline Text Editor", "text")]
        };
        foreach (var (label, tag) in ops)
            OpCombo.Items.Add(new ComboBoxItem { Content = label, Tag = tag });
        OpCombo.SelectedIndex = 0;
        if (!string.IsNullOrWhiteSpace(preferred) && preferred != "auto")
            SelectByTag(OpCombo, preferred);
        _loading = false;
        UpdateOptionPanels();
    }

    private void SetupPreviewForCategory(string path, string cat)
    {
        EmptyState.Visibility = Visibility.Collapsed;
        MediaPreviewPanel.Visibility = Visibility.Collapsed;
        ImagePreviewPanel.Visibility = Visibility.Collapsed;
        PdfPreviewPanel.Visibility = Visibility.Collapsed;
        TextEditorPanel.Visibility = Visibility.Collapsed;

        if (cat is "video" or "audio")
        {
            MediaPreviewPanel.Visibility = Visibility.Visible;
            AudioOnlyBanner.Visibility = cat == "audio" ? Visibility.Visible : Visibility.Collapsed;
            Player.Visibility = cat == "video" ? Visibility.Visible : Visibility.Collapsed;
            Player.Source = new Uri(path);
            Player.Pause();
            _isPlaying = false;
            PlayPauseBtn.Content = "Play";
            TrimStartBox.Text = "00:00";
            TrimEndBox.Text = _mediaDuration > 0 ? FormatTime(_mediaDuration) : "end";
            GifEndBox.Text = Math.Min(4.0, _mediaDuration > 0 ? _mediaDuration : 4.0).ToString("0.0", CultureInfo.InvariantCulture);
            MediaTimeText.Text = $"00:00.0 / {FormatTime(_mediaDuration)}";
            MediaSeekSlider.Maximum = Math.Max(1, _mediaDuration);
            MediaSeekSlider.Value = 0;
        }
        else if (cat == "image")
        {
            ImagePreviewPanel.Visibility = Visibility.Visible;
            ImgViewOriginal.IsChecked = true;
            LoadBitmapInto(ImgPreview, path);
        }
        else if (cat == "pdf")
        {
            PdfPreviewPanel.Visibility = Visibility.Visible;
            _pdfPage = 1;
            _ = RenderCurrentPdfPageAsync();
        }
        else
        {
            TextEditorPanel.Visibility = Visibility.Visible;
            TxtEditorBox.Text = File.ReadAllText(path);
            UpdateTxtStats();
        }
    }

    private async Task RenderCurrentPdfPageAsync()
    {
        if (string.IsNullOrEmpty(_currentPath) || _category != "pdf") return;
        PdfPageText.Text = $"Page {_pdfPage} / {_pdfPageCount}";
        var tmp = Path.Combine(_configService.AppDataDir, "edit_pdf_preview.png");
        try
        {
            var doc = await _bridge.RunSingleAsync(["--cmd", "edit-pdf-preview", "--src", _currentPath, "--out-path", tmp, "--options", JsonSerializer.Serialize(new { page = _pdfPage, dpi = 110 })]);
            if (doc is null) return;
            using (doc)
            {
                var r = doc.RootElement;
                if (r.GetProperty("event").GetString() == "preview")
                {
                    _pdfPageCount = r.GetProperty("page_count").GetInt32();
                    PdfPageText.Text = $"Page {_pdfPage} / {_pdfPageCount}";
                    LoadBitmapInto(PdfPreviewImg, tmp);
                }
            }
        }
        catch { }
    }

    private static void LoadBitmapInto(System.Windows.Controls.Image target, string path)
    {
        if (!File.Exists(path)) return;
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

    private void UpdateOptionPanels()
    {
        if (OpCombo is null || PanelTrim is null) return;
        var op = TagOf(OpCombo, "");
        PanelTrim.Visibility = Visibility.Collapsed;
        PanelSplit.Visibility = Visibility.Collapsed;
        PanelChop.Visibility = Visibility.Collapsed;
        PanelSpeed.Visibility = Visibility.Collapsed;
        PanelReframe.Visibility = Visibility.Collapsed;
        PanelAddMedia.Visibility = Visibility.Collapsed;
        PanelVolume.Visibility = Visibility.Collapsed;
        PanelAudioJoin.Visibility = Visibility.Collapsed;
        PanelSilence.Visibility = Visibility.Collapsed;
        PanelCensor.Visibility = Visibility.Collapsed;
        PanelSubtitles.Visibility = Visibility.Collapsed;
        PanelSnapshot.Visibility = Visibility.Collapsed;
        PanelGif.Visibility = Visibility.Collapsed;
        PanelImgCrop.Visibility = Visibility.Collapsed;
        PanelImgResize.Visibility = Visibility.Collapsed;
        PanelImgRotate.Visibility = Visibility.Collapsed;
        PanelImgAdjust.Visibility = Visibility.Collapsed;
        PanelImgOverlay.Visibility = Visibility.Collapsed;
        PanelPdf.Visibility = Visibility.Collapsed;
        PanelTextTools.Visibility = Visibility.Collapsed;
        if (PanelSlate is not null) PanelSlate.Visibility = Visibility.Collapsed;

        if (_category == "slate" || op == "slate")
        {
            if (PanelSlate is not null) PanelSlate.Visibility = Visibility.Visible;
            if (SlatePreviewPanel is not null)
            {
                EmptyState.Visibility = Visibility.Collapsed;
                MediaPreviewPanel.Visibility = Visibility.Collapsed;
                ImagePreviewPanel.Visibility = Visibility.Collapsed;
                PdfPreviewPanel.Visibility = Visibility.Collapsed;
                TextEditorPanel.Visibility = Visibility.Collapsed;
                SlatePreviewPanel.Visibility = Visibility.Visible;
                UpdateSlatePreview();
            }
            return;
        }
        if (SlatePreviewPanel is not null) SlatePreviewPanel.Visibility = Visibility.Collapsed;

        if (_category == "text" || _category == "other")
        {
            PanelTextTools.Visibility = Visibility.Visible;
            return;
        }

        if (_category is "video" or "audio")
        {
            switch (op)
            {
                case "trim": PanelTrim.Visibility = Visibility.Visible; TrimFastCopyCheck.Visibility = _category == "video" ? Visibility.Visible : Visibility.Collapsed; break;
                case "split": PanelSplit.Visibility = Visibility.Visible; SyncSubPanels(); break;
                case "chop": PanelChop.Visibility = Visibility.Visible; break;
                case "remove_silence": PanelSilence.Visibility = Visibility.Visible; break;
                case "censor": PanelCensor.Visibility = Visibility.Visible; CensorTimeGrid.Visibility = Visibility.Visible; break;
                case "subtitles": PanelSubtitles.Visibility = Visibility.Visible; break;
                case "speed": PanelSpeed.Visibility = Visibility.Visible; SpeedMuteCheck.Visibility = _category == "video" ? Visibility.Visible : Visibility.Collapsed; break;
                case "reframe": PanelReframe.Visibility = Visibility.Visible; break;
                case "add_media": PanelAddMedia.Visibility = Visibility.Visible; SyncSubPanels(); break;
                case "volume": PanelVolume.Visibility = Visibility.Visible; ReverseCheck.Visibility = _category == "audio" ? Visibility.Visible : Visibility.Collapsed; break;
                case "join_mix": PanelAudioJoin.Visibility = Visibility.Visible; break;
                case "snapshot": PanelSnapshot.Visibility = Visibility.Visible; break;
                case "gif": PanelGif.Visibility = Visibility.Visible; break;
            }
            DrawTimeline();
        }
        else if (_category == "image")
        {
            switch (op)
            {
                case "crop": PanelImgCrop.Visibility = Visibility.Visible; SyncSubPanels(); break;
                case "resize": PanelImgResize.Visibility = Visibility.Visible; break;
                case "rotate_flip": PanelImgRotate.Visibility = Visibility.Visible; break;
                case "adjust": PanelImgAdjust.Visibility = Visibility.Visible; break;
                case "censor": PanelCensor.Visibility = Visibility.Visible; CensorTimeGrid.Visibility = Visibility.Collapsed; break;
                case "overlay": PanelImgOverlay.Visibility = Visibility.Visible; break;
            }
            if (op != "censor") ImgCensorRect.Visibility = Visibility.Collapsed;
        }
        else if (_category == "pdf")
        {
            PanelPdf.Visibility = Visibility.Visible;
            PdfPagesRow.Visibility = op is "extract" or "delete" or "rotate" or "reorder" ? Visibility.Visible : Visibility.Collapsed;
            PdfPagesLabel.Text = op == "reorder" ? "New order ('reverse' or 3,1,2)" : op == "rotate" ? "Pages ('all' or 1-3, 5)" : "Pages (e.g. 1-3, 5)";
            if (op == "reorder") PdfPagesBox.Text = "reverse";
            else if (op == "rotate") PdfPagesBox.Text = "all";
            PdfChunkRow.Visibility = op == "split" ? Visibility.Visible : Visibility.Collapsed;
            PdfRotateRow.Visibility = op == "rotate" ? Visibility.Visible : Visibility.Collapsed;
            PdfInsertRow.Visibility = op == "insert" ? Visibility.Visible : Visibility.Collapsed;
            PdfStampRow.Visibility = op == "watermark" ? Visibility.Visible : Visibility.Collapsed;
            PdfSigRow.Visibility = op == "stamp_sig" ? Visibility.Visible : Visibility.Collapsed;
            PdfProtectRow.Visibility = op == "protect" ? Visibility.Visible : Visibility.Collapsed;
            if (op == "stamp_sig") { RefreshMySignatures(); UpdatePdfSigMarker(); }
            else PdfSigMarker.Visibility = Visibility.Collapsed;
        }
    }

    private void SyncSubPanels()
    {
        if (SplitModeCombo is not null && SplitTsPanel is not null && SplitIntervalPanel is not null)
        {
            var isTs = TagOf(SplitModeCombo, "timestamps") == "timestamps";
            SplitTsPanel.Visibility = isTs ? Visibility.Visible : Visibility.Collapsed;
            SplitIntervalPanel.Visibility = isTs ? Visibility.Collapsed : Visibility.Visible;
        }
        if (AddMediaModeCombo is not null && AddOverlayOpts is not null && AddAudioOpts is not null && AddJoinOpts is not null)
        {
            var mm = TagOf(AddMediaModeCombo, "overlay");
            AddOverlayOpts.Visibility = mm == "overlay" ? Visibility.Visible : Visibility.Collapsed;
            AddAudioOpts.Visibility = mm == "audio" ? Visibility.Visible : Visibility.Collapsed;
            AddJoinOpts.Visibility = mm == "join" ? Visibility.Visible : Visibility.Collapsed;
        }
        if (ImgAspectCombo is not null && ImgCustomCropGrid is not null && ImgAnchorCombo is not null)
        {
            var custom = TagOf(ImgAspectCombo, "1:1") == "custom";
            ImgCustomCropGrid.Visibility = custom ? Visibility.Visible : Visibility.Collapsed;
            ImgAnchorCombo.Visibility = custom ? Visibility.Collapsed : Visibility.Visible;
        }
    }

    private Dictionary<string, object?> BuildOptions(string op)
    {
        var opts = new Dictionary<string, object?> { ["op"] = op };
        if (_category is "video" or "audio")
        {
            switch (op)
            {
                case "trim":
                    opts["start"] = TrimStartBox.Text.Trim();
                    opts["end"] = TrimEndBox.Text.Trim();
                    opts["fast_copy"] = TrimFastCopyCheck.IsChecked == true;
                    break;
                case "split":
                    opts["split_mode"] = TagOf(SplitModeCombo, "timestamps");
                    opts["timestamps"] = SplitTsBox.Text.Trim();
                    opts["chunk_seconds"] = ParseDouble(SplitChunkBox.Text, 30);
                    break;
                case "chop":
                    opts["ranges"] = ChopRangesBox.Text.Trim();
                    break;
                case "speed":
                    opts["speed"] = ParseDouble(SpeedBox.Text, 1.0);
                    opts["mute_audio"] = SpeedMuteCheck.IsChecked == true;
                    break;
                case "reframe":
                    opts["aspect"] = TagOf(ReframeAspectCombo, "9:16");
                    opts["reframe_mode"] = TagOf(ReframeModeCombo, "crop");
                    opts["anchor"] = TagOf(ReframeAnchorCombo, "center");
                    opts["rotate"] = (int)ParseDouble(TagOf(ReframeRotateCombo, "0"), 0);
                    opts["flip_h"] = ReframeFlipHCheck.IsChecked == true;
                    opts["flip_v"] = ReframeFlipVCheck.IsChecked == true;
                    break;
                case "add_media":
                    opts["media_mode"] = TagOf(AddMediaModeCombo, "overlay");
                    opts["extra_paths"] = _extraPaths;
                    opts["extra_path"] = _extraPaths.FirstOrDefault() ?? "";
                    opts["position"] = TagOf(OvPosCombo, "bottom-right");
                    opts["scale_pct"] = ParseDouble(OvScaleBox.Text, 25);
                    opts["opacity"] = ParseDouble(OvOpacityBox.Text, 100);
                    opts["start_sec"] = OvStartBox.Text.Trim();
                    opts["end_sec"] = OvEndBox.Text.Trim();
                    opts["audio_mode"] = TagOf(AddAudioModeCombo, "mix");
                    opts["orig_volume"] = ParseDouble(OrigVolBox.Text, 100);
                    opts["add_volume"] = ParseDouble(AddedVolBox.Text, 100);
                    opts["offset_sec"] = AddOffsetBox.Text.Trim();
                    opts["loop_audio"] = LoopAudioCheck.IsChecked == true;
                    opts["image_duration"] = ParseDouble(JoinImgDurBox.Text, 3);
                    break;
                case "volume":
                    opts["volume_pct"] = VolSlider.Value;
                    opts["mute"] = VolSlider.Value < 0.5;
                    opts["normalize"] = VolNormCheck.IsChecked == true;
                    opts["fade_in"] = FadeInBox.Text.Trim();
                    opts["fade_out"] = FadeOutBox.Text.Trim();
                    opts["reverse"] = ReverseCheck.IsChecked == true;
                    break;
                case "join_mix":
                    opts["audio_mode"] = TagOf(AudJoinModeCombo, "join");
                    opts["extra_paths"] = _extraPaths;
                    opts["extra_path"] = _extraPaths.FirstOrDefault() ?? "";
                    opts["orig_volume"] = ParseDouble(AudOrigVolBox.Text, 100);
                    opts["add_volume"] = ParseDouble(AudAddVolBox.Text, 100);
                    opts["offset_sec"] = AudOffsetBox.Text.Trim();
                    break;
                case "snapshot":
                    opts["timestamp"] = SnapTimeBox.Text.Trim();
                    break;
                case "gif":
                    opts["start"] = GifStartBox.Text.Trim();
                    opts["end"] = GifEndBox.Text.Trim();
                    opts["fps"] = (int)ParseDouble(GifFpsBox.Text, 12);
                    opts["width"] = (int)ParseDouble(GifWidthBox.Text, 480);
                    break;
                case "remove_silence":
                    opts["noise_db"] = ParseDouble(SilNoiseBox.Text, -30);
                    opts["min_silence"] = ParseDouble(SilMinBox.Text, 0.5);
                    opts["margin_sec"] = ParseDouble(SilMarginBox.Text, 0.15);
                    break;
                case "censor":
                    opts["censor_mode"] = TagOf(CensorModeCombo, "pixelate");
                    opts["strength"] = (int)Math.Round(CensorStrengthSlider.Value);
                    opts["x_pct"] = ParseDouble(CensorXBox.Text, 25);
                    opts["y_pct"] = ParseDouble(CensorYBox.Text, 25);
                    opts["w_pct"] = ParseDouble(CensorWBox.Text, 30);
                    opts["h_pct"] = ParseDouble(CensorHBox.Text, 20);
                    opts["start_sec"] = CensorStartBox.Text.Trim();
                    opts["end_sec"] = CensorEndBox.Text.Trim();
                    break;
                case "subtitles":
                    opts["extra_path"] = _extraPaths.FirstOrDefault() ?? "";
                    opts["font_size"] = (int)ParseDouble(SubFontSizeBox.Text, 22);
                    opts["margin_v"] = (int)ParseDouble(SubMarginBox.Text, 24);
                    break;
            }
        }
        else if (_category == "image")
        {
            switch (op)
            {
                case "crop":
                    opts["aspect"] = TagOf(ImgAspectCombo, "1:1");
                    opts["anchor"] = TagOf(ImgAnchorCombo, "center");
                    opts["crop_x"] = ParseDouble(CropXBox.Text, 10);
                    opts["crop_y"] = ParseDouble(CropYBox.Text, 10);
                    opts["crop_w"] = ParseDouble(CropWBox.Text, 80);
                    opts["crop_h"] = ParseDouble(CropHBox.Text, 80);
                    break;
                case "resize":
                    opts["width"] = (int)ParseDouble(ImgWBox.Text, 0);
                    opts["height"] = (int)ParseDouble(ImgHBox.Text, 0);
                    opts["scale_pct"] = ParseDouble(ImgScaleBox.Text, 50);
                    opts["keep_aspect"] = ImgKeepAspectCheck.IsChecked == true;
                    break;
                case "rotate_flip":
                    opts["angle"] = ParseDouble(ImgAngleBox.Text, 90);
                    opts["flip_h"] = ImgFlipHCheck.IsChecked == true;
                    opts["flip_v"] = ImgFlipVCheck.IsChecked == true;
                    break;
                case "adjust":
                    opts["brightness"] = ImgBrightSlider.Value;
                    opts["contrast"] = ImgContrastSlider.Value;
                    opts["saturation"] = ImgSatSlider.Value;
                    opts["sharpness"] = ImgSharpSlider.Value;
                    opts["blur_radius"] = ImgBlurSlider.Value;
                    opts["grayscale"] = ImgGrayCheck.IsChecked == true;
                    opts["invert"] = ImgInvertCheck.IsChecked == true;
                    break;
                case "censor":
                    opts["censor_mode"] = TagOf(CensorModeCombo, "pixelate");
                    opts["strength"] = (int)Math.Round(CensorStrengthSlider.Value);
                    opts["x_pct"] = ParseDouble(CensorXBox.Text, 25);
                    opts["y_pct"] = ParseDouble(CensorYBox.Text, 25);
                    opts["w_pct"] = ParseDouble(CensorWBox.Text, 30);
                    opts["h_pct"] = ParseDouble(CensorHBox.Text, 20);
                    break;
                case "overlay":
                    opts["text"] = ImgWmTextBox.Text.Trim();
                    opts["extra_path"] = _extraPaths.FirstOrDefault() ?? "";
                    opts["position"] = TagOf(ImgOvPosCombo, "bottom-right");
                    opts["opacity"] = ParseDouble(ImgOvOpacityBox.Text, 80);
                    break;
            }
        }
        else if (_category == "pdf")
        {
            opts["pages"] = op == "stamp_sig" ? PdfSigPagesBox.Text.Trim() : PdfPagesBox.Text.Trim();
            opts["order"] = PdfPagesBox.Text.Trim();
            opts["chunk_pages"] = (int)ParseDouble(PdfChunkBox.Text, 1);
            opts["angle"] = (int)ParseDouble(TagOf(PdfRotateCombo, "90"), 90);
            opts["extra_path"] = _extraPaths.FirstOrDefault() ?? "";
            opts["position"] = PdfInsertPosBox.Text.Trim();
            opts["text"] = PdfWmBox.Text.Trim();
            opts["add_page_numbers"] = PdfPageNumsCheck.IsChecked == true;
            opts["x_pct"] = ParseDouble(PdfSigXBox.Text, 75);
            opts["y_pct"] = ParseDouble(PdfSigYBox.Text, 82);
            opts["width_pct"] = ParseDouble(PdfSigWBox.Text, 24);
            opts["protect_mode"] = TagOf(PdfProtectModeCombo, "lock");
            opts["password"] = PdfPasswordBox.Text;
        }
        return opts;
    }

    private async void Apply_Click(object sender, RoutedEventArgs e)
    {
        var op = TagOf(OpCombo, "");
        if (_slateMode || _category == "slate" || op == "slate")
        {
            await ApplySlateAsync();
            return;
        }
        if (string.IsNullOrEmpty(_currentPath) || !File.Exists(_currentPath)) return;
        if (string.IsNullOrEmpty(op)) return;

        ErrorBox.Visibility = Visibility.Collapsed;
        ResultBox.Visibility = Visibility.Collapsed;
        ProgressRow.Visibility = Visibility.Visible;
        EditProgressBar.Value = 5;
        EditStageText.Text = "Starting…";
        ApplyBtn.IsEnabled = false;
        _cts?.Dispose();
        _cts = new CancellationTokenSource();

        var outDir = ResolveOutDir(_currentPath);
        var optsJson = JsonSerializer.Serialize(BuildOptions(op));

        try
        {
            await _bridge.StreamAsync(
                ["--cmd", "edit-run", "--src", _currentPath, "--out-dir", outDir, "--options", optsJson],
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
                                var p = r.GetProperty("progress").GetDouble();
                                EditProgressBar.Value = p;
                                EditStageText.Text = $"{Math.Round(p)}% · {r.GetProperty("stage").GetString()}";
                            }
                            else if (ev == "done")
                            {
                                EditProgressBar.Value = 100;
                                EditStageText.Text = "Done";
                                _lastOutputPath = r.GetProperty("output_path").GetString() ?? "";
                                var note = r.GetProperty("note").GetString() ?? "Done";
                                var sz = r.GetProperty("output_size").GetInt64();
                                ResultText.Text = $"Saved {Path.GetFileName(_lastOutputPath)} ({FormatBytes(sz)}) · {note}";
                                ResultBox.Visibility = Visibility.Visible;
                                ChainEditBtn.IsEnabled = File.Exists(_lastOutputPath);
                                OpenOutBtn.IsEnabled = File.Exists(_lastOutputPath);
                                RevealOutBtn.IsEnabled = File.Exists(_lastOutputPath);
                                _setStatus($"Edit: {note} → {Path.GetFileName(_lastOutputPath)}");
                                FileProcessed?.Invoke(_lastOutputPath, "Edit");
                                if (_category == "image" && File.Exists(_lastOutputPath))
                                {
                                    ImgViewEdited.IsChecked = true;
                                    LoadBitmapInto(ImgPreview, _lastOutputPath);
                                }
                            }
                            else if (ev == "error")
                            {
                                ShowError(r.GetProperty("error").GetString() ?? "Edit failed.");
                            }
                        });
                    }
                }, _cts.Token);
        }
        catch (OperationCanceledException) { EditStageText.Text = "Cancelled"; }
        catch (Exception ex) { ShowError(ex.Message); }
        finally
        {
            ApplyBtn.IsEnabled = true;
            ProgressRow.Visibility = Visibility.Collapsed;
        }
    }

    private async Task ApplySlateAsync()
    {
        ErrorBox.Visibility = Visibility.Collapsed;
        ResultBox.Visibility = Visibility.Collapsed;
        ProgressRow.Visibility = Visibility.Visible;
        EditProgressBar.Value = 8;
        EditStageText.Text = "Building slate…";
        ApplyBtn.IsEnabled = false;
        _cts?.Dispose();
        _cts = new CancellationTokenSource();

        var media = !string.IsNullOrEmpty(_slateMediaPath) ? _slateMediaPath : _currentPath;
        var outDir = !string.IsNullOrEmpty(media) && File.Exists(media)
            ? ResolveOutDir(media)
            : (!string.IsNullOrWhiteSpace(_config.EditCustomOutputDir) ? _config.EditCustomOutputDir : Environment.GetFolderPath(Environment.SpecialFolder.MyPictures));

        var optsJson = JsonSerializer.Serialize(new
        {
            width = (int)ParseDouble(SlateWBox.Text, 1080),
            height = (int)ParseDouble(SlateHBox.Text, 1080),
            bg_color = SlateColorBox.Text.Trim(),
            dpi = 300,
            media_path = media,
            audio_path = _slateAudioPath,
            fit_mode = TagOf(SlateFitCombo, "fit"),
            scale_pct = ParseDouble(SlateScaleBox.Text, 90),
            x_pct = ParseDouble(SlateXBox.Text, 50),
            y_pct = ParseDouble(SlateYBox.Text, 50),
            title_text = SlateTitleBox.Text,
            output_type = TagOf(SlateOutputCombo, "auto"),
            duration_sec = ParseDouble(SlateDurBox.Text, 5)
        });

        try
        {
            await _bridge.StreamAsync(["--cmd", "edit-slate", "--out-dir", outDir, "--options", optsJson], doc =>
            {
                using (doc)
                {
                    var r = doc.RootElement;
                    var ev = r.GetProperty("event").GetString();
                    Dispatcher.Invoke(() =>
                    {
                        if (ev == "progress")
                        {
                            var p = r.GetProperty("progress").GetDouble();
                            EditProgressBar.Value = p;
                            EditStageText.Text = $"{Math.Round(p)}% · {r.GetProperty("stage").GetString()}";
                        }
                        else if (ev == "done")
                        {
                            _lastOutputPath = r.GetProperty("output_path").GetString() ?? "";
                            var note = r.GetProperty("note").GetString() ?? "Done";
                            var sz = r.GetProperty("output_size").GetInt64();
                            ResultText.Text = $"Saved {Path.GetFileName(_lastOutputPath)} ({FormatBytes(sz)}) · {note}";
                            ResultBox.Visibility = Visibility.Visible;
                            ChainEditBtn.IsEnabled = OpenOutBtn.IsEnabled = RevealOutBtn.IsEnabled = File.Exists(_lastOutputPath);
                            _setStatus($"Edit Slate: {note} → {Path.GetFileName(_lastOutputPath)}");
                            FileProcessed?.Invoke(_lastOutputPath, "Edit");
                        }
                        else if (ev == "error") ShowError(r.GetProperty("error").GetString() ?? "Slate export failed.");
                    });
                }
            }, _cts.Token);
        }
        catch (OperationCanceledException) { EditStageText.Text = "Cancelled"; }
        catch (Exception ex) { ShowError(ex.Message); }
        finally
        {
            ApplyBtn.IsEnabled = true;
            ProgressRow.Visibility = Visibility.Collapsed;
        }
    }

    private void NewSlate_Click(object sender, RoutedEventArgs e) => OpenSlateMode(null, "pas3x4");

    private void SlatePreset_Changed(object sender, SelectionChangedEventArgs e)
    {
        if (_loading || SlatePresetCombo is null || SlateWBox is null || SlateHBox is null) return;
        var tag = TagOf(SlatePresetCombo, "custom");
        var parts = tag.Split('x');
        if (parts.Length == 2)
        {
            _loading = true;
            SlateWBox.Text = parts[0];
            SlateHBox.Text = parts[1];
            _loading = false;
        }
        UpdateSlatePreview();
    }

    private void SlateColor_Click(object sender, RoutedEventArgs e)
    {
        if (sender is FrameworkElement { Tag: string hex })
        {
            SlateColorBox.Text = hex;
            UpdateSlatePreview();
        }
    }

    private void SlateFit_Changed(object sender, SelectionChangedEventArgs e)
    {
        if (SlateFitCombo is null || SlateCustomGrid is null) return;
        SlateCustomGrid.Visibility = TagOf(SlateFitCombo, "fit") == "custom" ? Visibility.Visible : Visibility.Collapsed;
        UpdateSlatePreview();
    }

    private void SlatePickMedia_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new Microsoft.Win32.OpenFileDialog { Title = "Pick image, video, or audio for slate", Filter = "Media|*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.mp4;*.mkv;*.mov;*.webm;*.mp3;*.wav;*.m4a;*.flac;*.ogg;*.opus|All files|*.*" };
        if (dlg.ShowDialog() != true) return;
        _slateMediaPath = dlg.FileName;
        SlateMediaBox.Text = Path.GetFileName(dlg.FileName);
        UpdateSlatePreview();
    }

    private void SlateClearMedia_Click(object sender, RoutedEventArgs e) { _slateMediaPath = ""; SlateMediaBox.Text = ""; UpdateSlatePreview(); }

    private void SlatePickAudio_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new Microsoft.Win32.OpenFileDialog { Title = "Pick audio track for slate MP4", Filter = "Audio|*.mp3;*.wav;*.m4a;*.flac;*.ogg;*.opus;*.aac|All files|*.*" };
        if (dlg.ShowDialog() != true) return;
        _slateAudioPath = dlg.FileName;
        SlateAudioBox.Text = Path.GetFileName(dlg.FileName);
        UpdateSlatePreview();
    }

    private void SlateClearAudio_Click(object sender, RoutedEventArgs e) { _slateAudioPath = ""; SlateAudioBox.Text = ""; UpdateSlatePreview(); }
    private void SlatePreview_Changed(object sender, TextChangedEventArgs e) { if (!_loading) UpdateSlatePreview(); }
    private void SlatePreviewHost_SizeChanged(object sender, SizeChangedEventArgs e) => UpdateSlatePreview();

    private void UpdateSlatePreview()
    {
        if (SlatePreviewBox is null || SlatePreviewPanel is null || SlateWBox is null || SlateHBox is null) return;
        double tw = Math.Max(32, ParseDouble(SlateWBox.Text, 354));
        double th = Math.Max(32, ParseDouble(SlateHBox.Text, 472));
        double maxW = Math.Max(140, SlatePreviewPanel.ActualWidth - 48);
        double maxH = Math.Max(140, SlatePreviewPanel.ActualHeight - 54);
        double scale = Math.Min(maxW / tw, maxH / th);
        SlatePreviewBox.Width = Math.Max(36, tw * scale);
        SlatePreviewBox.Height = Math.Max(36, th * scale);
        SlatePreviewDimText.Text = $"{(int)tw} × {(int)th} px";

        var colText = (SlateColorBox.Text ?? "#FFFFFF").Trim();
        if (string.Equals(colText, "transparent", StringComparison.OrdinalIgnoreCase))
        {
            SlatePreviewBox.Background = System.Windows.Media.Brushes.Transparent;
        }
        else
        {
            try
            {
                var c = (System.Windows.Media.Color)System.Windows.Media.ColorConverter.ConvertFromString(colText);
                SlatePreviewBox.Background = new System.Windows.Media.SolidColorBrush(c);
            }
            catch { }
        }

        var media = !string.IsNullOrEmpty(_slateMediaPath) ? _slateMediaPath : _currentPath;
        if (!string.IsNullOrEmpty(media) && File.Exists(media))
        {
            var ext = Path.GetExtension(media).ToLowerInvariant();
            if (ext is ".png" or ".jpg" or ".jpeg" or ".webp" or ".bmp" or ".tiff" or ".tif")
            {
                LoadBitmapInto(SlatePreviewImg, media);
                SlatePreviewImg.Stretch = TagOf(SlateFitCombo, "fit") == "cover" ? System.Windows.Media.Stretch.UniformToFill : System.Windows.Media.Stretch.Uniform;
                SlatePreviewImg.Visibility = Visibility.Visible;
                SlatePreviewMediaBadge.Visibility = Visibility.Collapsed;
            }
            else
            {
                SlatePreviewImg.Visibility = Visibility.Collapsed;
                SlatePreviewMediaBadge.Text = $"{ext.TrimStart('.').ToUpperInvariant()}: {Path.GetFileName(media)}";
                SlatePreviewMediaBadge.Visibility = Visibility.Visible;
            }
        }
        else
        {
            SlatePreviewImg.Visibility = Visibility.Collapsed;
            SlatePreviewMediaBadge.Visibility = Visibility.Collapsed;
        }

        var title = SlateTitleBox.Text?.Trim() ?? "";
        SlatePreviewTitleLabel.Text = title;
        SlatePreviewTitleLabel.Visibility = string.IsNullOrEmpty(title) ? Visibility.Collapsed : Visibility.Visible;
    }

    private void ShowError(string msg)
    {
        ErrorText.Text = msg;
        ErrorBox.Visibility = Visibility.Visible;
    }

    private string ResolveOutDir(string srcPath)
    {
        if (!_config.EditSaveBesideSource && !string.IsNullOrWhiteSpace(_config.EditCustomOutputDir))
        {
            Directory.CreateDirectory(_config.EditCustomOutputDir);
            return _config.EditCustomOutputDir;
        }
        return Path.GetDirectoryName(srcPath) ?? Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
    }

    private void StopPlayer()
    {
        _timer.Stop();
        _isPlaying = false;
        try { Player.Stop(); Player.Source = null; } catch { }
        if (PlayPauseBtn is not null) PlayPauseBtn.Content = "Play";
    }

    private string CurrentPlayerTime()
    {
        var sec = Player.Position.TotalSeconds;
        return FormatTime(Math.Max(0, sec));
    }

    private static string FormatTime(double seconds)
    {
        if (seconds < 0 || double.IsNaN(seconds)) seconds = 0;
        var ts = TimeSpan.FromSeconds(seconds);
        return ts.TotalHours >= 1
            ? $"{(int)ts.TotalHours:00}:{ts.Minutes:00}:{ts.Seconds:00}"
            : $"{ts.Minutes:00}:{ts.Seconds:00}.{ts.Milliseconds / 100}";
    }

    private static string FormatBytes(long bytes)
    {
        if (bytes < 1024) return $"{bytes} B";
        string[] u = ["KB", "MB", "GB"];
        double v = bytes / 1024.0;
        int i = 0;
        while (v >= 1024 && i < u.Length - 1) { v /= 1024; i++; }
        return $"{(v >= 10 ? v.ToString("0.0") : v.ToString("0.00"))} {u[i]}";
    }

    private static double ParseDouble(string? s, double fallback) =>
        double.TryParse((s ?? "").Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out var v) ? v : fallback;

    private static string TagOf(System.Windows.Controls.ComboBox cb, string fallback) => (cb.SelectedItem as ComboBoxItem)?.Tag?.ToString() ?? fallback;

    private static void SelectByTag(System.Windows.Controls.ComboBox cb, string tag)
    {
        for (int i = 0; i < cb.Items.Count; i++)
            if (cb.Items[i] is ComboBoxItem ci && string.Equals(ci.Tag?.ToString(), tag, StringComparison.OrdinalIgnoreCase))
            { cb.SelectedIndex = i; return; }
    }

    private void Timer_Tick(object? sender, EventArgs e)
    {
        if (_isSeeking || Player.Source is null) return;
        _updatingSlider = true;
        MediaSeekSlider.Value = Player.Position.TotalSeconds;
        MediaTimeText.Text = $"{FormatTime(Player.Position.TotalSeconds)} / {FormatTime(_mediaDuration)}";
        _updatingSlider = false;
        DrawTimeline();
    }

    private void Player_MediaOpened(object sender, RoutedEventArgs e)
    {
        if (Player.NaturalDuration.HasTimeSpan)
        {
            _mediaDuration = Player.NaturalDuration.TimeSpan.TotalSeconds;
            MediaSeekSlider.Maximum = Math.Max(0.1, _mediaDuration);
            MediaTimeText.Text = $"00:00.0 / {FormatTime(_mediaDuration)}";
            DrawTimeline();
        }
    }

    private void Player_MediaEnded(object sender, RoutedEventArgs e)
    {
        _timer.Stop();
        _isPlaying = false;
        PlayPauseBtn.Content = "Play";
    }

    private void PlayPause_Click(object sender, RoutedEventArgs e)
    {
        if (Player.Source is null) return;
        if (_isPlaying) { Player.Pause(); _timer.Stop(); _isPlaying = false; PlayPauseBtn.Content = "Play"; }
        else { Player.Play(); _timer.Start(); _isPlaying = true; PlayPauseBtn.Content = "Pause"; }
    }

    private void StopMedia_Click(object sender, RoutedEventArgs e) { Player.Stop(); _timer.Stop(); _isPlaying = false; PlayPauseBtn.Content = "Play"; MediaSeekSlider.Value = 0; }
    private void Seek_MouseDown(object sender, System.Windows.Input.MouseButtonEventArgs e) => _isSeeking = true;
    private void Seek_MouseUp(object sender, System.Windows.Input.MouseButtonEventArgs e) { _isSeeking = false; Player.Position = TimeSpan.FromSeconds(MediaSeekSlider.Value); }
    private void Seek_Changed(object sender, RoutedPropertyChangedEventArgs<double> e) { if (!_updatingSlider && _isSeeking) MediaTimeText.Text = $"{FormatTime(e.NewValue)} / {FormatTime(_mediaDuration)}"; }

    private void SetTrimStart_Click(object sender, RoutedEventArgs e) { TrimStartBox.Text = CurrentPlayerTime(); SelectByTag(OpCombo, "trim"); UpdateOptionPanels(); }
    private void SetTrimEnd_Click(object sender, RoutedEventArgs e) { TrimEndBox.Text = CurrentPlayerTime(); SelectByTag(OpCombo, "trim"); UpdateOptionPanels(); }
    private void SetSnapTime_Click(object sender, RoutedEventArgs e) { SnapTimeBox.Text = CurrentPlayerTime(); }

    private void AddSplitMark_Click(object sender, RoutedEventArgs e)
    {
        var t = CurrentPlayerTime();
        SplitTsBox.Text = string.IsNullOrWhiteSpace(SplitTsBox.Text) ? t : $"{SplitTsBox.Text.Trim()}, {t}";
        SelectByTag(OpCombo, "split");
        UpdateOptionPanels();
    }

    private void ChopMarkIn_Click(object sender, RoutedEventArgs e) { _chopInMark = CurrentPlayerTime(); ChopPendingText.Text = $"In: {_chopInMark}"; }
    private void ChopMarkOut_Click(object sender, RoutedEventArgs e)
    {
        var start = string.IsNullOrEmpty(_chopInMark) ? "00:00.0" : _chopInMark;
        var range = $"{start}-{CurrentPlayerTime()}";
        ChopRangesBox.Text = string.IsNullOrWhiteSpace(ChopRangesBox.Text) ? range : $"{ChopRangesBox.Text.Trim()}, {range}";
        _chopInMark = "";
        ChopPendingText.Text = "";
    }

    private void SpeedPreset_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: string s }) SpeedBox.Text = s; }
    private void VolPreset_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: string v }) VolSlider.Value = ParseDouble(v, 100); }
    private void VolSlider_Changed(object sender, RoutedPropertyChangedEventArgs<double> e) { if (VolPctLabel is not null) VolPctLabel.Text = $"{Math.Round(e.NewValue)}%"; }
    private void ImgAngle_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: string a }) ImgAngleBox.Text = a; }

    private void OpCombo_Changed(object sender, SelectionChangedEventArgs e) { if (!_loading) UpdateOptionPanels(); }
    private void SubOption_Changed(object sender, SelectionChangedEventArgs e) { if (!_loading) SyncSubPanels(); }

    private void ImgPreviewToggle_Changed(object sender, RoutedEventArgs e)
    {
        if (!IsLoaded || ImgPreview is null) return;
        var path = (ImgViewEdited.IsChecked == true && File.Exists(_lastOutputPath)) ? _lastOutputPath : _currentPath;
        if (File.Exists(path)) LoadBitmapInto(ImgPreview, path);
    }

    private void PdfPrev_Click(object sender, RoutedEventArgs e) { if (_pdfPage > 1) { _pdfPage--; _ = RenderCurrentPdfPageAsync(); } }
    private void PdfNext_Click(object sender, RoutedEventArgs e) { if (_pdfPage < _pdfPageCount) { _pdfPage++; _ = RenderCurrentPdfPageAsync(); } }

    private void PickExtraMedia_Click(object sender, RoutedEventArgs e)
    {
        var op = TagOf(OpCombo, "");
        var isMulti = (op == "add_media" && TagOf(AddMediaModeCombo, "") == "join") || (op == "join_mix" && TagOf(AudJoinModeCombo, "") == "join");
        var filter = op == "subtitles" ? "Subtitles|*.srt;*.vtt;*.ass|All files|*.*"
            : op == "stamp_sig" ? "PNG Signature|*.png|Images|*.png;*.jpg;*.webp"
            : _category == "pdf" ? "PDF Files|*.pdf"
            : _category == "image" ? "Images|*.png;*.jpg;*.jpeg;*.webp"
            : "Media|*.mp4;*.mkv;*.mov;*.webm;*.mp3;*.wav;*.m4a;*.flac;*.ogg;*.opus;*.png;*.jpg;*.jpeg;*.webp|All files|*.*";
        var dlg = new Microsoft.Win32.OpenFileDialog { Multiselect = isMulti, Filter = filter, Title = "Select extra file(s)" };
        if (dlg.ShowDialog() != true) return;
        _extraPaths = dlg.FileNames;
        var label = _extraPaths.Length == 1 ? Path.GetFileName(_extraPaths[0]) : $"{_extraPaths.Length} files selected";
        ExtraMediaBox.Text = label;
        AudExtraBox.Text = label;
        ImgOvBox.Text = label;
        PdfInsertBox.Text = label;
        SubFileBox.Text = label;
        PdfSigPathBox.Text = label;
    }

    private void ExtractSigFromExtrak_Click(object sender, RoutedEventArgs e)
    {
        var desc = string.IsNullOrEmpty(_currentPath) ? _category : Path.GetFileName(_currentPath);
        RequestSignatureFromExtrak?.Invoke(desc);
    }

    private void MySigsCombo_Changed(object sender, SelectionChangedEventArgs e)
    {
        if (_loading || MySigsCombo is null) return;
        var p = (MySigsCombo.SelectedItem as ComboBoxItem)?.Tag?.ToString() ?? "";
        if (!string.IsNullOrEmpty(p) && File.Exists(p))
        {
            _extraPaths = [p];
            PdfSigPathBox.Text = Path.GetFileName(p);
        }
    }

    private void PdfUseCurrentPage_Click(object sender, RoutedEventArgs e) => PdfSigPagesBox.Text = _pdfPage.ToString();
    private void PdfUseLastPage_Click(object sender, RoutedEventArgs e) => PdfSigPagesBox.Text = "last";

    private void PdfPreview_MouseDown(object sender, System.Windows.Input.MouseButtonEventArgs e)
    {
        if (_category != "pdf" || PdfPreviewImg.ActualWidth <= 1 || PdfPreviewImg.ActualHeight <= 1) return;
        if (TagOf(OpCombo, "") != "stamp_sig") return;
        var pt = e.GetPosition(PdfPreviewImg);
        var xp = Math.Clamp(pt.X / PdfPreviewImg.ActualWidth * 100.0, 0, 100);
        var yp = Math.Clamp(pt.Y / PdfPreviewImg.ActualHeight * 100.0, 0, 100);
        PdfSigXBox.Text = xp.ToString("0.0", CultureInfo.InvariantCulture);
        PdfSigYBox.Text = yp.ToString("0.0", CultureInfo.InvariantCulture);
        UpdatePdfSigMarker();
    }

    private void UpdatePdfSigMarker()
    {
        if (PdfSigMarker is null || PdfPreviewImg is null || PdfPreviewImg.ActualWidth <= 1 || PdfPreviewImg.ActualHeight <= 1) return;
        var xp = Math.Clamp(ParseDouble(PdfSigXBox.Text, 75), 0, 100) / 100.0;
        var yp = Math.Clamp(ParseDouble(PdfSigYBox.Text, 82), 0, 100) / 100.0;
        var wp = Math.Clamp(ParseDouble(PdfSigWBox.Text, 24), 5, 85) / 100.0;
        var w = PdfPreviewImg.ActualWidth * wp;
        var h = Math.Max(18, w * 0.42);
        var x = Math.Clamp(PdfPreviewImg.ActualWidth * xp - w / 2.0, 0, Math.Max(0, PdfPreviewImg.ActualWidth - w));
        var y = Math.Clamp(PdfPreviewImg.ActualHeight * yp - h / 2.0, 0, Math.Max(0, PdfPreviewImg.ActualHeight - h));
        PdfSigMarker.Width = w;
        PdfSigMarker.Height = h;
        Canvas.SetLeft(PdfSigMarker, x);
        Canvas.SetTop(PdfSigMarker, y);
        PdfSigMarker.Visibility = Visibility.Visible;
    }

    // --- Interactive Image Censor Drag Box ---
    private System.Windows.Rect GetDisplayedImageRect()
    {
        if (ImgPreview.Source is not BitmapSource bmp || ImgPreviewHost.ActualWidth <= 0 || ImgPreviewHost.ActualHeight <= 0)
            return new System.Windows.Rect();
        double cw = ImgPreviewHost.ActualWidth, ch = ImgPreviewHost.ActualHeight;
        double scale = Math.Min(cw / bmp.PixelWidth, ch / bmp.PixelHeight);
        double dw = bmp.PixelWidth * scale, dh = bmp.PixelHeight * scale;
        return new System.Windows.Rect((cw - dw) / 2.0, (ch - dh) / 2.0, dw, dh);
    }

    private void ImgBox_MouseDown(object sender, System.Windows.Input.MouseButtonEventArgs e)
    {
        if (_category != "image" || TagOf(OpCombo, "") != "censor") return;
        _imgDragging = true;
        _imgDragStart = e.GetPosition(ImgPreviewHost);
        ImgPreviewHost.CaptureMouse();
    }

    private void ImgBox_MouseMove(object sender, System.Windows.Input.MouseEventArgs e)
    {
        if (!_imgDragging) return;
        var cur = e.GetPosition(ImgPreviewHost);
        var x = Math.Min(_imgDragStart.X, cur.X);
        var y = Math.Min(_imgDragStart.Y, cur.Y);
        var w = Math.Abs(cur.X - _imgDragStart.X);
        var h = Math.Abs(cur.Y - _imgDragStart.Y);
        Canvas.SetLeft(ImgCensorRect, x);
        Canvas.SetTop(ImgCensorRect, y);
        ImgCensorRect.Width = w;
        ImgCensorRect.Height = h;
        ImgCensorRect.Visibility = Visibility.Visible;
    }

    private void ImgBox_MouseUp(object sender, System.Windows.Input.MouseButtonEventArgs e)
    {
        if (!_imgDragging) return;
        _imgDragging = false;
        ImgPreviewHost.ReleaseMouseCapture();
        var imgRect = GetDisplayedImageRect();
        if (imgRect.Width <= 1 || imgRect.Height <= 1) return;
        var cur = e.GetPosition(ImgPreviewHost);
        var x0 = Math.Clamp((Math.Min(_imgDragStart.X, cur.X) - imgRect.Left) / imgRect.Width * 100.0, 0, 98);
        var y0 = Math.Clamp((Math.Min(_imgDragStart.Y, cur.Y) - imgRect.Top) / imgRect.Height * 100.0, 0, 98);
        var x1 = Math.Clamp((Math.Max(_imgDragStart.X, cur.X) - imgRect.Left) / imgRect.Width * 100.0, x0 + 2, 100);
        var y1 = Math.Clamp((Math.Max(_imgDragStart.Y, cur.Y) - imgRect.Top) / imgRect.Height * 100.0, y0 + 2, 100);
        CensorXBox.Text = x0.ToString("0.0", CultureInfo.InvariantCulture);
        CensorYBox.Text = y0.ToString("0.0", CultureInfo.InvariantCulture);
        CensorWBox.Text = (x1 - x0).ToString("0.0", CultureInfo.InvariantCulture);
        CensorHBox.Text = (y1 - y0).ToString("0.0", CultureInfo.InvariantCulture);
    }

    // --- Visual Timeline Range Canvas ---
    private static double ParseTimeSec(string? raw, double fallback)
    {
        var s = (raw ?? "").Trim();
        if (string.IsNullOrEmpty(s)) return fallback;
        if (string.Equals(s, "end", StringComparison.OrdinalIgnoreCase)) return fallback;
        var parts = s.Split(':');
        try
        {
            if (parts.Length == 1) return Math.Max(0, double.Parse(parts[0], CultureInfo.InvariantCulture));
            if (parts.Length == 2) return Math.Max(0, int.Parse(parts[0]) * 60.0 + double.Parse(parts[1], CultureInfo.InvariantCulture));
            if (parts.Length == 3) return Math.Max(0, int.Parse(parts[0]) * 3600.0 + int.Parse(parts[1]) * 60.0 + double.Parse(parts[2], CultureInfo.InvariantCulture));
        }
        catch { }
        return fallback;
    }

    private void TimelineCanvas_SizeChanged(object sender, SizeChangedEventArgs e) => DrawTimeline();

    private void DrawTimeline()
    {
        if (TimelineCanvas is null || TimelineCanvas.ActualWidth <= 4 || _mediaDuration <= 0.05) return;
        TimelineCanvas.Children.Clear();
        double cw = TimelineCanvas.ActualWidth, ch = TimelineCanvas.ActualHeight;

        var startS = Math.Clamp(ParseTimeSec(TrimStartBox?.Text, 0), 0, _mediaDuration);
        var endS = Math.Clamp(ParseTimeSec(TrimEndBox?.Text, _mediaDuration), startS, _mediaDuration);
        double sx = startS / _mediaDuration * cw;
        double ex = endS / _mediaDuration * cw;

        // Kept trim range highlight
        var keepRect = new System.Windows.Shapes.Rectangle { Width = Math.Max(2, ex - sx), Height = ch, Fill = new System.Windows.Media.SolidColorBrush(System.Windows.Media.Color.FromArgb(95, 76, 175, 80)) };
        Canvas.SetLeft(keepRect, sx);
        TimelineCanvas.Children.Add(keepRect);

        // Red chop zones
        var chopRaw = ChopRangesBox?.Text ?? "";
        foreach (var tok in chopRaw.Split([',', ';', '\n'], StringSplitOptions.RemoveEmptyEntries))
        {
            var idx = tok.IndexOf('-');
            if (idx <= 0) continue;
            var a = Math.Clamp(ParseTimeSec(tok[..idx], 0), 0, _mediaDuration);
            var b = Math.Clamp(ParseTimeSec(tok[(idx + 1)..], _mediaDuration), a, _mediaDuration);
            var rr = new System.Windows.Shapes.Rectangle { Width = Math.Max(2, (b - a) / _mediaDuration * cw), Height = ch, Fill = new System.Windows.Media.SolidColorBrush(System.Windows.Media.Color.FromArgb(145, 220, 60, 50)) };
            Canvas.SetLeft(rr, a / _mediaDuration * cw);
            TimelineCanvas.Children.Add(rr);
        }

        // Yellow split ticks
        var spRaw = SplitTsBox?.Text ?? "";
        foreach (var tok in spRaw.Split([',', ';', ' '], StringSplitOptions.RemoveEmptyEntries))
        {
            var t = Math.Clamp(ParseTimeSec(tok, -1), 0, _mediaDuration);
            if (t <= 0) continue;
            var line = new System.Windows.Shapes.Rectangle { Width = 2, Height = ch, Fill = System.Windows.Media.Brushes.Gold };
            Canvas.SetLeft(line, t / _mediaDuration * cw - 1);
            TimelineCanvas.Children.Add(line);
        }

        // Playhead
        var phX = Math.Clamp(Player.Position.TotalSeconds / _mediaDuration * cw, 0, cw - 2);
        var ph = new System.Windows.Shapes.Rectangle { Width = 2, Height = ch, Fill = System.Windows.Media.Brushes.White };
        Canvas.SetLeft(ph, phX);
        TimelineCanvas.Children.Add(ph);

        // In / Out draggable handles
        var inHandle = new System.Windows.Shapes.Rectangle { Width = 6, Height = ch, Fill = System.Windows.Media.Brushes.LimeGreen };
        Canvas.SetLeft(inHandle, Math.Clamp(sx - 3, 0, cw - 6));
        TimelineCanvas.Children.Add(inHandle);

        var outHandle = new System.Windows.Shapes.Rectangle { Width = 6, Height = ch, Fill = System.Windows.Media.Brushes.OrangeRed };
        Canvas.SetLeft(outHandle, Math.Clamp(ex - 3, 0, cw - 6));
        TimelineCanvas.Children.Add(outHandle);
    }

    private void Timeline_MouseDown(object sender, System.Windows.Input.MouseButtonEventArgs e)
    {
        if (_mediaDuration <= 0.05 || TimelineCanvas.ActualWidth <= 4) return;
        var pt = e.GetPosition(TimelineCanvas);
        double cw = TimelineCanvas.ActualWidth;
        double sx = Math.Clamp(ParseTimeSec(TrimStartBox.Text, 0), 0, _mediaDuration) / _mediaDuration * cw;
        double ex = Math.Clamp(ParseTimeSec(TrimEndBox.Text, _mediaDuration), 0, _mediaDuration) / _mediaDuration * cw;
        if (Math.Abs(pt.X - sx) <= 10) _timelineDrag = "in";
        else if (Math.Abs(pt.X - ex) <= 10) _timelineDrag = "out";
        else _timelineDrag = "seek";
        TimelineCanvas.CaptureMouse();
        ApplyTimelineDrag(pt.X);
    }

    private void Timeline_MouseMove(object sender, System.Windows.Input.MouseEventArgs e)
    {
        if (string.IsNullOrEmpty(_timelineDrag)) return;
        ApplyTimelineDrag(e.GetPosition(TimelineCanvas).X);
    }

    private void Timeline_MouseUp(object sender, System.Windows.Input.MouseButtonEventArgs e)
    {
        _timelineDrag = "";
        TimelineCanvas.ReleaseMouseCapture();
    }

    private void ApplyTimelineDrag(double x)
    {
        double frac = Math.Clamp(x / Math.Max(1, TimelineCanvas.ActualWidth), 0, 1);
        double sec = frac * _mediaDuration;
        if (_timelineDrag == "in")
        {
            TrimStartBox.Text = FormatTime(sec);
            SelectByTag(OpCombo, "trim");
            UpdateOptionPanels();
        }
        else if (_timelineDrag == "out")
        {
            TrimEndBox.Text = FormatTime(sec);
            SelectByTag(OpCombo, "trim");
            UpdateOptionPanels();
        }
        Player.Position = TimeSpan.FromSeconds(sec);
        MediaTimeText.Text = $"{FormatTime(sec)} / {FormatTime(_mediaDuration)}";
        DrawTimeline();
    }

    private void OpenFile_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new Microsoft.Win32.OpenFileDialog { Title = "Open any file to edit" };
        if (dlg.ShowDialog() == true) LoadFile(dlg.FileName);
    }

    private void Panel_DragOver(object sender, System.Windows.DragEventArgs e) { e.Effects = e.Data.GetDataPresent(System.Windows.DataFormats.FileDrop) ? System.Windows.DragDropEffects.Copy : System.Windows.DragDropEffects.None; e.Handled = true; }
    private void Panel_Drop(object sender, System.Windows.DragEventArgs e) { if (e.Data.GetData(System.Windows.DataFormats.FileDrop) is string[] files && files.Length > 0) LoadFile(files[0]); }

    private void OutputDir_Click(object sender, RoutedEventArgs e)
    {
        using var dlg = new System.Windows.Forms.FolderBrowserDialog { Description = "Select Edit output folder (Cancel to save beside source)" };
        if (dlg.ShowDialog() == System.Windows.Forms.DialogResult.OK && !string.IsNullOrWhiteSpace(dlg.SelectedPath))
        { _config.EditSaveBesideSource = false; _config.EditCustomOutputDir = dlg.SelectedPath; }
        else _config.EditSaveBesideSource = true;
        _configService.Save(_config);
        SyncOutputDirLabel();
    }

    private void ChainEdit_Click(object sender, RoutedEventArgs e) { if (File.Exists(_lastOutputPath)) LoadFile(_lastOutputPath); }
    private void OpenOutput_Click(object sender, RoutedEventArgs e) { if (File.Exists(_lastOutputPath)) Process.Start(new ProcessStartInfo(_lastOutputPath) { UseShellExecute = true }); }
    private void RevealOutput_Click(object sender, RoutedEventArgs e) { if (File.Exists(_lastOutputPath)) Process.Start("explorer.exe", $"/select,\"{_lastOutputPath}\""); }

    private void UpdateTxtStats()
    {
        if (TxtEditorBox is null || TxtStatsText is null) return;
        var t = TxtEditorBox.Text ?? "";
        var lines = t.Length == 0 ? 0 : t.Split('\n').Length;
        var words = string.IsNullOrWhiteSpace(t) ? 0 : t.Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries).Length;
        TxtStatsText.Text = $"{lines} lines · {words} words · {t.Length} chars";
    }

    private void TxtEditor_Changed(object sender, TextChangedEventArgs e) => UpdateTxtStats();

    private void TxtReplace_Click(object sender, RoutedEventArgs e)
    {
        var find = TxtFindBox.Text;
        if (string.IsNullOrEmpty(find)) return;
        var rep = TxtReplaceBox.Text ?? "";
        try
        {
            TxtEditorBox.Text = TxtRegexCheck.IsChecked == true
                ? Regex.Replace(TxtEditorBox.Text, find, rep)
                : TxtEditorBox.Text.Replace(find, rep);
        }
        catch (Exception ex) { ShowError($"Regex error: {ex.Message}"); }
    }

    private void TxtTransform_Click(object sender, RoutedEventArgs e)
    {
        if (sender is not FrameworkElement { Tag: string tag }) return;
        var t = TxtEditorBox.Text;
        try
        {
            TxtEditorBox.Text = tag switch
            {
                "pretty-json" => JsonSerializer.Serialize(JsonDocument.Parse(t), new JsonSerializerOptions { WriteIndented = true }),
                "min-json" => JsonSerializer.Serialize(JsonDocument.Parse(t)),
                "sort" => string.Join(Environment.NewLine, t.Replace("\r\n", "\n").Split('\n').OrderBy(l => l, StringComparer.OrdinalIgnoreCase)),
                "dedupe" => string.Join(Environment.NewLine, t.Replace("\r\n", "\n").Split('\n').Distinct()),
                "trim" => string.Join(Environment.NewLine, t.Replace("\r\n", "\n").Split('\n').Select(l => l.Trim())),
                "upper" => t.ToUpperInvariant(),
                "lower" => t.ToLowerInvariant(),
                "title" => CultureInfo.CurrentCulture.TextInfo.ToTitleCase(t.ToLowerInvariant()),
                _ => t
            };
        }
        catch (Exception ex) { ShowError(ex.Message); }
    }

    private void TxtSave_Click(object sender, RoutedEventArgs e)
    {
        if (string.IsNullOrEmpty(_currentPath)) return;
        File.WriteAllText(_currentPath, TxtEditorBox.Text);
        _lastOutputPath = _currentPath;
        ResultText.Text = $"Saved {Path.GetFileName(_currentPath)}";
        ResultBox.Visibility = Visibility.Visible;
        OpenOutBtn.IsEnabled = RevealOutBtn.IsEnabled = true;
        FileProcessed?.Invoke(_currentPath, "Edit");
    }

    private void TxtSaveAs_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new Microsoft.Win32.SaveFileDialog { FileName = Path.GetFileName(_currentPath), InitialDirectory = ResolveOutDir(_currentPath) };
        if (dlg.ShowDialog() != true) return;
        File.WriteAllText(dlg.FileName, TxtEditorBox.Text);
        _lastOutputPath = dlg.FileName;
        ResultText.Text = $"Saved {Path.GetFileName(dlg.FileName)}";
        ResultBox.Visibility = Visibility.Visible;
        OpenOutBtn.IsEnabled = RevealOutBtn.IsEnabled = true;
        FileProcessed?.Invoke(dlg.FileName, "Edit");
    }
}
