using System.Collections.ObjectModel;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using Utility.Models;
using Utility.Services;

namespace Utility.Controls;

public partial class GrappostPanel : System.Windows.Controls.UserControl
{
    private readonly UtilityConfigService _configService;
    private readonly UtilityConfig _config;
    private readonly PythonBridge _bridge;
    private readonly Action<string> _setStatus;
    private readonly ObservableCollection<GrappostItem> _items = [];
    private string? _previewUrl;
    private string? _previewTitle;
    private bool _batchMode;

    public event Action<string, string>? FileProcessed;

    public GrappostPanel(UtilityConfigService configService, UtilityConfig config, PythonBridge bridge, Action<string> setStatus)
    {
        _configService = configService;
        _config = config;
        _bridge = bridge;
        _setStatus = setStatus;
        InitializeComponent();

        DownloadsListBox.ItemsSource = _items;
        _items.CollectionChanged += (_, _) => UpdateState();
        foreach (var h in _configService.LoadGrappostHistory())
        {
            var item = new GrappostItem { Url = h.Url, PlatformLabel = string.IsNullOrWhiteSpace(h.PlatformLabel) ? "Web" : h.PlatformLabel, Title = h.Title, Mode = h.Mode, Engine = h.Engine, MetaText = h.MetaText, Folder = h.Folder, Status = "Done", Progress = 100, StageText = "Done", IsDone = true };
            foreach (var f in h.Files) item.Files.Add(f);
            _items.Add(item);
        }
        UpdateState();
    }

    public void ApplyMode(string? mode)
    {
        if (mode == "batch") { SetBatchMode(true); }
        else if (mode == "paste") { SetBatchMode(false); PasteFromClipboard(); }
        else if (mode == "lowres")
        {
            SetBatchMode(false);
            SelectByTag(ModeCombo, "video");
            SelectByTag(QualityCombo, "360");
        }
        else { SetBatchMode(false); }
    }

    public void QueueFromExternal(string url, string mode = "video", bool autoStart = false, string? quality = null)
    {
        if (string.IsNullOrWhiteSpace(url)) return;
        SetBatchMode(false);
        SelectByTag(ModeCombo, mode);
        if (!string.IsNullOrWhiteSpace(quality)) SelectByTag(QualityCombo, quality);
        UrlTextBox.Text = url.Trim();
        if (autoStart)
        {
            QueueStart(url.Trim(), null);
            UrlTextBox.Text = "";
        }
    }

    private static void SelectByTag(System.Windows.Controls.ComboBox cb, string tag)
    {
        for (int i = 0; i < cb.Items.Count; i++)
            if (cb.Items[i] is ComboBoxItem ci && string.Equals(ci.Tag?.ToString(), tag, StringComparison.OrdinalIgnoreCase))
            { cb.SelectedIndex = i; return; }
    }

    public void SaveHistory()
    {
        _configService.SaveGrappostHistory(_items.Where(i => i.IsDone).Select(i => new GrappostHistoryEntry
        {
            Url = i.Url, PlatformLabel = i.PlatformLabel, Title = i.Title, Mode = i.Mode, Engine = i.Engine, MetaText = i.MetaText, Files = i.Files.ToList(), Folder = i.Folder
        }));
    }

    public void CancelAll() { foreach (var i in _items) i.CancelSource?.Cancel(); }

    private void SetBatchMode(bool on)
    {
        _batchMode = on;
        SingleUrlRow.Visibility = on ? Visibility.Collapsed : Visibility.Visible;
        BatchUrlRow.Visibility = on ? Visibility.Visible : Visibility.Collapsed;
        ErrorStrip.Visibility = Visibility.Collapsed;
    }

    private void PasteFromClipboard()
    {
        if (System.Windows.Clipboard.ContainsText()) UrlTextBox.Text = System.Windows.Clipboard.GetText().Trim();
    }

    private void UpdateState()
    {
        var has = _items.Count > 0;
        EmptyState.Visibility = has ? Visibility.Collapsed : Visibility.Visible;
        DownloadsListBox.Visibility = has ? Visibility.Visible : Visibility.Collapsed;
        CountText.Text = _items.Count == 1 ? "1 download" : $"{_items.Count} downloads";
    }

    private void ShowError(string? msg)
    {
        ErrorStrip.Visibility = string.IsNullOrWhiteSpace(msg) ? Visibility.Collapsed : Visibility.Visible;
        ErrorStripText.Text = msg ?? "";
    }

    private static string DetectLabel(string raw)
    {
        if (!Uri.TryCreate(raw.Trim(), UriKind.Absolute, out var uri)) return "";
        var host = uri.Host.ToLowerInvariant();
        if (host.StartsWith("www.")) host = host[4..];
        if (host.Contains("youtube.com") || host == "youtu.be") return "YouTube";
        if (host.Contains("instagram.com") || host == "instagr.am") return "Instagram";
        if (host == "x.com" || host.EndsWith("twitter.com") || host == "vxtwitter.com" || host == "fxtwitter.com") return "Twitter / X";
        if (host.Contains("tiktok.com")) return "TikTok";
        if (host.Contains("reddit.com") || host == "redd.it") return "Reddit";
        if (host.Contains("facebook.com") || host == "fb.watch" || host == "fb.com") return "Facebook";
        if (host.Contains("threads.net") || host.Contains("threads.com")) return "Threads";
        if (host.Contains("pinterest.com") || host == "pin.it") return "Pinterest";
        if (host.Contains("twitch.tv")) return "Twitch";
        if (host.Contains("soundcloud.com")) return "SoundCloud";
        if (host.Contains("bilibili.com") || host == "b23.tv") return "Bilibili";
        if (host.Contains("vimeo.com")) return "Vimeo";
        if (host.Contains("dailymotion.com") || host == "dai.ly") return "Dailymotion";
        if (host.Contains("bsky.app")) return "Bluesky";
        if (host.Contains("tumblr.com")) return "Tumblr";
        if (host.Contains("imgur.com")) return "Imgur";
        if (host.Contains("pixiv.net")) return "Pixiv";
        return host;
    }

    private static string FormatBytes(long bytes)
    {
        if (bytes <= 0) return "";
        if (bytes < 1024) return $"{bytes} B";
        string[] u = ["KB", "MB", "GB"];
        double v = bytes / 1024.0;
        int i = 0;
        while (v >= 1024 && i < u.Length - 1) { v /= 1024; i++; }
        return $"{(v >= 10 ? v.ToString("0.0") : v.ToString("0.00"))} {u[i]}";
    }

    private static string TagOf(System.Windows.Controls.ComboBox cb, string fallback) => (cb.SelectedItem as ComboBoxItem)?.Tag?.ToString() ?? fallback;

    private string BuildOpts(out string mode)
    {
        mode = TagOf(ModeCombo, "video");
        return JsonSerializer.Serialize(new
        {
            mode,
            quality = TagOf(QualityCombo, "best"),
            container = TagOf(ContainerCombo, "mp4"),
            audio_format = TagOf(AudioCombo, "mp3"),
            subtitles = SubtitlesCheck.IsChecked == true,
            embed_metadata = MetadataCheck.IsChecked == true,
            allow_playlist = PlaylistCheck.IsChecked == true,
            playlist_range = PlaylistRangeBox?.Text?.Trim() ?? "",
            clip_start = ClipStartBox?.Text?.Trim() ?? "",
            clip_end = ClipEndBox?.Text?.Trim() ?? "",
            transcript_format = TranscriptFormatCombo is null ? "txt" : TagOf(TranscriptFormatCombo, "txt"),
            transcript_lang = TranscriptLangCombo is null ? "auto" : TagOf(TranscriptLangCombo, "auto")
        });
    }

    private void QueueStart(string url, string? knownTitle = null)
    {
        var opts = BuildOpts(out var mode);
        var label = DetectLabel(url);
        var item = new GrappostItem
        {
            Url = url, PlatformLabel = string.IsNullOrEmpty(label) ? "Web" : label, Title = knownTitle ?? url,
            Mode = mode, OptionsJson = opts, MetaText = mode == "audio" ? "Audio" : mode == "post" ? "All post media" : "Video",
            Status = "Queued", StageText = "Queued"
        };
        _items.Insert(0, item);
        _ = RunAsync(item);
    }

    private async Task RunAsync(GrappostItem item)
    {
        item.CancelSource?.Dispose();
        item.CancelSource = new CancellationTokenSource();
        item.IsRunning = true; item.IsDone = false; item.HasError = false; item.ErrorMessage = "";
        item.Progress = 2; item.Status = "Downloading"; item.StageText = "Starting…";
        item.Files.Clear();

        try
        {
            await _bridge.StreamAsync(
                ["--cmd", "grappost-download", "--url", item.Url, "--out-dir", _config.GrappostOutputDir, "--options", item.OptionsJson, "--settings", _configService.BuildGrappostSettingsJson(_config)],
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
                                var st = r.GetProperty("stage").GetString() ?? "";
                                var sp = r.TryGetProperty("speed", out var s) ? s.GetString() : "";
                                var eta = r.TryGetProperty("eta", out var et) ? et.GetString() : "";
                                var parts = new List<string>();
                                if (item.Progress > 1) parts.Add($"{Math.Round(item.Progress)}%");
                                if (!string.IsNullOrEmpty(sp)) parts.Add(sp!);
                                if (!string.IsNullOrEmpty(eta)) parts.Add($"ETA {eta}");
                                item.StageText = parts.Count > 0 ? string.Join(" · ", parts) : st;
                                item.Status = st == "Processing" ? "Processing" : "Downloading";
                            }
                            else if (ev == "done")
                            {
                                item.Progress = 100;
                                item.Title = r.GetProperty("title").GetString() ?? item.Title;
                                item.Engine = r.GetProperty("engine").GetString() ?? "";
                                item.Folder = r.GetProperty("folder").GetString() ?? "";
                                var cnt = r.GetProperty("media_count").GetInt32();
                                var sz = r.GetProperty("total_size").GetInt64();
                                item.Files.Clear();
                                foreach (var f in r.GetProperty("files").EnumerateArray())
                                    if (!string.IsNullOrEmpty(f.GetString())) item.Files.Add(f.GetString()!);
                                item.MetaText = $"{item.Engine} · {(cnt == 1 ? "1 file" : $"{cnt} files")} · {FormatBytes(sz)}";
                                item.Status = "Done"; item.IsDone = true;
                                _setStatus($"Grappost: saved {item.Title}");
                                SaveHistory();
                                if (item.Files.Count > 0) FileProcessed?.Invoke(item.Files[0], "Grappost");
                            }
                            else if (ev == "error") { item.HasError = true; item.ErrorMessage = r.GetProperty("error").GetString() ?? "Failed."; item.Status = "Failed"; }
                        });
                    }
                }, item.CancelSource.Token);
        }
        catch (OperationCanceledException) { item.Status = "Cancelled"; item.StageText = "Cancelled"; }
        catch (Exception ex) { item.HasError = true; item.ErrorMessage = ex.Message; item.Status = "Failed"; }
        finally { item.IsRunning = false; }
    }

    private void Url_TextChanged(object sender, TextChangedEventArgs e) { var l = DetectLabel(UrlTextBox.Text); PlatformBadge.Visibility = string.IsNullOrEmpty(l) ? Visibility.Collapsed : Visibility.Visible; PlatformBadgeText.Text = l; }
    private void Url_KeyDown(object sender, System.Windows.Input.KeyEventArgs e) { if (e.Key == Key.Enter) { e.Handled = true; Download_Click(sender, e); } }
    private void Mode_Changed(object sender, SelectionChangedEventArgs e)
    {
        if (ModeCombo is null || VideoOpts is null || AudioOpts is null) return;
        var m = TagOf(ModeCombo, "video");
        VideoOpts.Visibility = m == "video" ? Visibility.Visible : Visibility.Collapsed;
        AudioOpts.Visibility = m == "audio" ? Visibility.Visible : Visibility.Collapsed;
        if (TranscriptOpts is not null) TranscriptOpts.Visibility = m == "transcript" ? Visibility.Visible : Visibility.Collapsed;
        if (ClipOpts is not null) ClipOpts.Visibility = m is "video" or "audio" ? Visibility.Visible : Visibility.Collapsed;
    }

    private void Playlist_Changed(object sender, RoutedEventArgs e)
    {
        if (PlaylistRangeBox is not null && PlaylistCheck is not null)
            PlaylistRangeBox.Visibility = PlaylistCheck.IsChecked == true ? Visibility.Visible : Visibility.Collapsed;
    }
    private void Paste_Click(object sender, RoutedEventArgs e) => PasteFromClipboard();
    private void BatchToggle_Click(object sender, RoutedEventArgs e) => SetBatchMode(!_batchMode);

    private async void Inspect_Click(object sender, RoutedEventArgs e)
    {
        var url = UrlTextBox.Text.Trim();
        if (string.IsNullOrEmpty(url)) { ShowError("Paste a URL first."); return; }
        ShowError(null); InspectButton.IsEnabled = false; InspectButton.Content = "Inspecting…";
        try
        {
            var doc = await _bridge.RunSingleAsync(["--cmd", "grappost-probe", "--url", url, "--settings", _configService.BuildGrappostSettingsJson(_config)]);
            if (doc is null) return;
            using (doc)
            {
                var r = doc.RootElement;
                if (r.GetProperty("event").GetString() == "error") { ShowError(r.GetProperty("error").GetString()); return; }
                var d = r.GetProperty("data");
                _previewUrl = d.GetProperty("url").GetString();
                _previewTitle = d.GetProperty("title").GetString();
                PreviewTitle.Text = _previewTitle;
                PreviewMeta.Text = $"{d.GetProperty("platform_label").GetString()} · {d.GetProperty("uploader").GetString()} · route: {d.GetProperty("engine_hint").GetString()}";
                PreviewStrip.Visibility = Visibility.Visible;
                if (d.TryGetProperty("recommended_mode", out var rm) && rm.GetString() == "post") ModeCombo.SelectedIndex = 1;
            }
        }
        catch (Exception ex) { ShowError(ex.Message); }
        finally { InspectButton.IsEnabled = true; InspectButton.Content = "Inspect"; }
    }

    private async void Download_Click(object sender, RoutedEventArgs e)
    {
        ShowError(null);
        if (_batchMode)
        {
            var text = BatchTextBox.Text.Trim();
            if (string.IsNullOrEmpty(text)) { ShowError("Paste one or more URLs."); return; }
            var b64 = Convert.ToBase64String(Encoding.UTF8.GetBytes(text));
            var doc = await _bridge.RunSingleAsync(["--cmd", "grappost-parse", "--text-b64", b64]);
            if (doc is null) return;
            using (doc)
            {
                var arr = doc.RootElement.GetProperty("items");
                if (arr.GetArrayLength() == 0) { ShowError("No valid URLs found."); return; }
                foreach (var el in arr.EnumerateArray()) QueueStart(el.GetProperty("url").GetString()!);
                BatchTextBox.Text = "";
                _setStatus($"Grappost: queued {arr.GetArrayLength()} URL(s).");
            }
            return;
        }
        var url = UrlTextBox.Text.Trim();
        if (string.IsNullOrEmpty(url)) { ShowError("Paste a YouTube, Instagram, or Twitter / X URL."); return; }
        QueueStart(url, _previewUrl == url ? _previewTitle : null);
        UrlTextBox.Text = ""; PreviewStrip.Visibility = Visibility.Collapsed; _previewUrl = null; _previewTitle = null;
    }

    private void DownloadPreview_Click(object sender, RoutedEventArgs e) { if (!string.IsNullOrEmpty(_previewUrl)) { QueueStart(_previewUrl, _previewTitle); UrlTextBox.Text = ""; PreviewStrip.Visibility = Visibility.Collapsed; _previewUrl = null; _previewTitle = null; } }
    private void DismissPreview_Click(object sender, RoutedEventArgs e) { PreviewStrip.Visibility = Visibility.Collapsed; _previewUrl = null; _previewTitle = null; }
    private void OpenFolder_Click(object sender, RoutedEventArgs e) { Directory.CreateDirectory(_config.GrappostOutputDir); Process.Start("explorer.exe", $"\"{_config.GrappostOutputDir}\""); }
    private void Cancel_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: GrappostItem i }) i.CancelSource?.Cancel(); }
    private void Open_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: GrappostItem i } && i.Files.Count > 0 && File.Exists(i.Files[0])) Process.Start(new ProcessStartInfo(i.Files[0]) { UseShellExecute = true }); }
    private void Reveal_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: GrappostItem i }) { if (i.Files.Count == 1 && File.Exists(i.Files[0])) Process.Start("explorer.exe", $"/select,\"{i.Files[0]}\""); else if (Directory.Exists(i.Folder)) Process.Start("explorer.exe", $"\"{i.Folder}\""); } }
    private async void Retry_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: GrappostItem i }) await RunAsync(i); }
    private void Remove_Click(object sender, RoutedEventArgs e) { if (sender is FrameworkElement { Tag: GrappostItem i }) { i.CancelSource?.Cancel(); _items.Remove(i); SaveHistory(); } }
    private void ClearCompleted_Click(object sender, RoutedEventArgs e) { foreach (var d in _items.Where(i => i.IsDone || i.HasError || i.Status == "Cancelled").ToList()) _items.Remove(d); SaveHistory(); }
}
