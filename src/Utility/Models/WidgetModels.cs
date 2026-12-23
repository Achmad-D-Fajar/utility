using System.IO;
using System.Windows;

namespace Utility.Models;

public sealed class WidgetFeatureDef
{
    public string Id { get; init; } = "";
    public string Title { get; init; } = "";
    public string Group { get; init; } = "";
    public string Tab { get; init; } = "konvert";
    public string? Arg { get; init; }
    public string IconUri { get; init; } = "pack://application:,,,/Assets/utility.ico";
    public string Subtitle { get; init; } = "";
}

public sealed class RecentToolEntry
{
    public string FeatureId { get; set; } = "";
    public DateTime LastUsedUtc { get; set; } = DateTime.UtcNow;
    public int OpenCount { get; set; } = 1;
}

public sealed class RecentFileEntry
{
    public string FilePath { get; set; } = "";
    public string FileName { get; set; } = "";
    public string ExtLabel { get; set; } = "";
    public long SizeBytes { get; set; }
    public string LastTool { get; set; } = "";
    public DateTime LastUsedUtc { get; set; } = DateTime.UtcNow;
}

public sealed class WidgetWorkspaceState
{
    public List<string> PinnedFeatureIds { get; set; } = [];
    public List<RecentToolEntry> RecentTools { get; set; } = [];
    public List<RecentFileEntry> RecentFiles { get; set; } = [];
}

public sealed class DropActionSuggestion
{
    public string Title { get; init; } = "";
    public string ToolLabel { get; init; } = "";
    public string Tab { get; init; } = "konvert";
    public string? Arg { get; init; }
    public string? Quality { get; init; }
    public bool AutoStart { get; init; }
    public string IconUri { get; init; } = "pack://application:,,,/Assets/utility.ico";
    public bool IsPrimary { get; init; }
    public Visibility EnterBadgeVisibility => IsPrimary ? Visibility.Visible : Visibility.Collapsed;
    public Visibility ArrowVisibility => IsPrimary ? Visibility.Collapsed : Visibility.Visible;
}

public sealed class DropInspectionResult
{
    public string BadgeText { get; init; } = "";
    public string PrimaryName { get; init; } = "";
    public string MetaText { get; init; } = "";
    public string? PreviewImagePath { get; init; }
    public bool IsUrl { get; init; }
    public string Url { get; init; } = "";
    public string[] Files { get; init; } = [];
    public List<DropActionSuggestion> Suggestions { get; init; } = [];
}

public sealed class PipelineDef
{
    public string Id { get; init; } = "";
    public string Title { get; init; } = "";
    public string Subtitle { get; init; } = "";
    public string IconUri { get; init; } = "pack://application:,,,/Assets/utility.ico";
}

public static class PipelineCatalog
{
    public static readonly IReadOnlyList<PipelineDef> All =
    [
        new() { Id = "sticker-webp", Title = "Cutout → Sticker WebP", Subtitle = "BgDel (outline+shadow) → Kompress WebP", IconUri = WidgetFeatureCatalog.BgDelIcon },
        new() { Id = "pasfoto-red", Title = "Cutout → Pas Foto 3×4 Red", Subtitle = "BgDel → Edit Slate 354×472 #DB1514 JPG", IconUri = WidgetFeatureCatalog.EditIcon },
        new() { Id = "pasfoto-blue", Title = "Cutout → Pas Foto 3×4 Blue", Subtitle = "BgDel → Edit Slate 354×472 #0B4FA8 JPG", IconUri = WidgetFeatureCatalog.EditIcon },
        new() { Id = "img-compress-pdf", Title = "Images → Compress → 1 PDF", Subtitle = "Kompress each image → Konvert Merge PDF", IconUri = WidgetFeatureCatalog.KonvertIcon },
        new() { Id = "sig-sign-pdf", Title = "Extract Signature → Sign PDF", Subtitle = "Extrak PNG signature → Edit PDF stamp", IconUri = WidgetFeatureCatalog.ExtrakIcon },
        new() { Id = "vid-silence-10mb", Title = "Video → Cut Silence → 10 MB", Subtitle = "Edit Remove Silence → Kompress 10 MB", IconUri = WidgetFeatureCatalog.KompressIcon },
        new() { Id = "logo-to-qr", Title = "Logo Cutout → Branded QR", Subtitle = "BgDel cutout → Kyuer center logo", IconUri = WidgetFeatureCatalog.KyuerIcon }
    ];
}

public static class WidgetFeatureCatalog
{
    public const string KonvertIcon = "pack://application:,,,/Assets/konvert.ico";
    public const string GrappostIcon = "pack://application:,,,/Assets/grappost.ico";
    public const string BgDelIcon = "pack://application:,,,/Assets/bgdel.ico";
    public const string KompressIcon = "pack://application:,,,/Assets/kompress.ico";
    public const string EditIcon = "pack://application:,,,/Assets/edit.ico";
    public const string ExtrakIcon = "pack://application:,,,/Assets/extrak.ico";
    public const string KyuerIcon = "pack://application:,,,/Assets/kyuer.ico";

    public static readonly IReadOnlyList<WidgetFeatureDef> All =
    [
        // Konvert
        new() { Id = "konvert:doc-pdf", Title = "Doc ↔ PDF & Office", Group = "Konvert", Tab = "konvert", Arg = "doc-pdf", IconUri = KonvertIcon, Subtitle = "Word, PDF, PPT, Excel" },
        new() { Id = "konvert:img-pdf", Title = "Image → PDF & Merge", Group = "Konvert", Tab = "konvert", Arg = "img-pdf", IconUri = KonvertIcon, Subtitle = "Combine into one PDF" },
        new() { Id = "konvert:contact-sheet", Title = "Image Grid / Contact Sheet", Group = "Konvert", Tab = "konvert", Arg = "img-pdf", IconUri = KonvertIcon, Subtitle = "2×2 / 3×3 screenshots → PDF" },
        new() { Id = "konvert:img-img", Title = "Image ↔ Image", Group = "Konvert", Tab = "konvert", Arg = "img-img", IconUri = KonvertIcon, Subtitle = "PNG, JPG, WebP, HEIC" },
        new() { Id = "konvert:vid-vid", Title = "Video ↔ Video", Group = "Konvert", Tab = "konvert", Arg = "vid-vid", IconUri = KonvertIcon, Subtitle = "MP4, MKV, WebM, MOV" },
        new() { Id = "konvert:aud-aud", Title = "Audio ↔ Audio", Group = "Konvert", Tab = "konvert", Arg = "aud-aud", IconUri = KonvertIcon, Subtitle = "MP3, WAV, FLAC, Opus" },
        new() { Id = "konvert:vid-aud", Title = "Video → Audio", Group = "Konvert", Tab = "konvert", Arg = "vid-aud", IconUri = KonvertIcon, Subtitle = "Extract MP3 / WAV" },
        new() { Id = "konvert:data-arc", Title = "Data & Archives", Group = "Konvert", Tab = "konvert", Arg = "data-arc", IconUri = KonvertIcon, Subtitle = "CSV, JSON, YAML, ZIP" },

        // Grappost
        new() { Id = "grappost:single", Title = "YouTube / IG / X / More", Group = "Grappost", Tab = "grappost", Arg = "single", IconUri = GrappostIcon, Subtitle = "17+ sites + 1,000 generic" },
        new() { Id = "grappost:lowres", Title = "Low-Res Video (360p/144p)", Group = "Grappost", Tab = "grappost", Arg = "lowres", IconUri = GrappostIcon, Subtitle = "Small file downloads" },
        new() { Id = "grappost:transcript", Title = "Download Transcript (TXT)", Group = "Grappost", Tab = "grappost", Arg = "transcript", IconUri = GrappostIcon, Subtitle = "Clean captions / SRT" },
        new() { Id = "grappost:batch", Title = "Batch URLs", Group = "Grappost", Tab = "grappost", Arg = "batch", IconUri = GrappostIcon, Subtitle = "Queue multiple links" },
        new() { Id = "grappost:paste", Title = "Paste Clipboard Link", Group = "Grappost", Tab = "grappost", Arg = "paste", IconUri = GrappostIcon, Subtitle = "Grab copied URL" },

        // BgDel
        new() { Id = "bgdel:transparent", Title = "Remove Background (AI)", Group = "BgDel", Tab = "bgdel", Arg = "transparent", IconUri = BgDelIcon, Subtitle = "Transparent PNG cutout" },
        new() { Id = "bgdel:sticker", Title = "Sticker Outline & Shadow", Group = "BgDel", Tab = "bgdel", Arg = "sticker", IconUri = BgDelIcon, Subtitle = "White border + drop shadow" },
        new() { Id = "bgdel:batch", Title = "Batch Cutout Folder", Group = "BgDel", Tab = "bgdel", Arg = "batch", IconUri = BgDelIcon, Subtitle = "Process many images" },

        // Kompress
        new() { Id = "kompress:balanced", Title = "Compress Anything (Auto)", Group = "Kompress", Tab = "kompress", Arg = "balanced", IconUri = KompressIcon, Subtitle = "Shrink any file offline" },
        new() { Id = "kompress:target", Title = "Target File Size (MB/KB)", Group = "Kompress", Tab = "kompress", Arg = "target", IconUri = KompressIcon, Subtitle = "Hit exact upload limit" },
        new() { Id = "kompress:media", Title = "Compress Video / Audio", Group = "Kompress", Tab = "kompress", Arg = "media", IconUri = KompressIcon, Subtitle = "H.264/H.265 + AAC/Opus" },
        new() { Id = "kompress:docs", Title = "Compress PDF & Office", Group = "Kompress", Tab = "kompress", Arg = "docs", IconUri = KompressIcon, Subtitle = "Shrink PDF, DOCX, PPTX" },
        new() { Id = "kompress:pack", Title = "Pack Files to ZIP / XZ", Group = "Kompress", Tab = "kompress", Arg = "pack", IconUri = KompressIcon, Subtitle = "DEFLATE-9 / LZMA-9" },

        // Edit
        new() { Id = "edit:trim", Title = "Trim / Snip Media", Group = "Edit", Tab = "edit", Arg = "trim", IconUri = EditIcon, Subtitle = "Cut start/end of video or audio" },
        new() { Id = "edit:chop", Title = "Split & Chop Sections", Group = "Edit", Tab = "edit", Arg = "chop", IconUri = EditIcon, Subtitle = "Remove middle parts or split" },
        new() { Id = "edit:speed", Title = "Speed Up / Slow Down", Group = "Edit", Tab = "edit", Arg = "speed", IconUri = EditIcon, Subtitle = "0.25x to 4x video & audio" },
        new() { Id = "edit:reframe", Title = "Reframe & Add Media", Group = "Edit", Tab = "edit", Arg = "reframe", IconUri = EditIcon, Subtitle = "9:16/1:1, overlay, join, audio" },
        new() { Id = "edit:volume", Title = "Volume & Audio Boost", Group = "Edit", Tab = "edit", Arg = "volume", IconUri = EditIcon, Subtitle = "0–400%, mute, normalize, fade" },
        new() { Id = "edit:stamp_sig", Title = "Sign / Stamp PDF", Group = "Edit", Tab = "edit", Arg = "stamp_sig", IconUri = EditIcon, Subtitle = "Stamp signature from Extrak" },
        new() { Id = "edit:slate", Title = "Custom Slate / Pas Foto", Group = "Edit", Tab = "edit", Arg = "slate", IconUri = EditIcon, Subtitle = "Color & size canvas (PNG/MP4)" },
        new() { Id = "edit:auto", Title = "Edit Image / PDF / Text", Group = "Edit", Tab = "edit", Arg = "auto", IconUri = EditIcon, Subtitle = "Crop, censor, lock, inline text" },

        // Extrak
        new() { Id = "extrak:snip-ocr", Title = "Snip Screen → OCR Text", Group = "Extrak", Tab = "extrak", Arg = "snip-ocr", IconUri = ExtrakIcon, Subtitle = "Capture any area as text" },
        new() { Id = "extrak:snip-color", Title = "Pick Screen Color", Group = "Extrak", Tab = "extrak", Arg = "snip-color", IconUri = ExtrakIcon, Subtitle = "Eyedropper with pixel loupe" },
        new() { Id = "extrak:ocr", Title = "Extract Text / Palette", Group = "Extrak", Tab = "extrak", Arg = "ocr", IconUri = ExtrakIcon, Subtitle = "OCR, colors & swatches" },
        new() { Id = "extrak:signature", Title = "Extract Signature (PNG)", Group = "Extrak", Tab = "extrak", Arg = "signature", IconUri = ExtrakIcon, Subtitle = "Clean transparent ink cutout" },
        new() { Id = "extrak:qr", Title = "Scan QR & Barcodes", Group = "Extrak", Tab = "extrak", Arg = "qr", IconUri = ExtrakIcon, Subtitle = "QR, Wi-Fi, EAN, Code128" },
        new() { Id = "extrak:transcribe", Title = "Video / Audio → Text", Group = "Extrak", Tab = "extrak", Arg = "transcribe", IconUri = ExtrakIcon, Subtitle = "Offline Whisper + SRT/VTT" },
        new() { Id = "extrak:assets", Title = "PDF/Office Assets & Meta", Group = "Extrak", Tab = "extrak", Arg = "assets", IconUri = ExtrakIcon, Subtitle = "Images, tables, EXIF, hashes" },

        // Kyuer
        new() { Id = "kyuer:url", Title = "Custom QR Code (URL/Text)", Group = "Kyuer", Tab = "kyuer", Arg = "url", IconUri = KyuerIcon, Subtitle = "Styled dots, gradient, logo, SVG" },
        new() { Id = "kyuer:wifi", Title = "Wi-Fi Join QR Card", Group = "Kyuer", Tab = "kyuer", Arg = "wifi", IconUri = KyuerIcon, Subtitle = "Printable Wi-Fi scan card" },
        new() { Id = "kyuer:vcard", Title = "vCard Contact QR", Group = "Kyuer", Tab = "kyuer", Arg = "vcard", IconUri = KyuerIcon, Subtitle = "Name, phone, email, web" },
        new() { Id = "kyuer:batch", Title = "Bulk CSV → QR Folder", Group = "Kyuer", Tab = "kyuer", Arg = "batch", IconUri = KyuerIcon, Subtitle = "Generate many QRs from CSV" }
    ];

    public static WidgetFeatureDef? Find(string id) =>
        All.FirstOrDefault(f => string.Equals(f.Id, id, StringComparison.OrdinalIgnoreCase));

    public static WidgetFeatureDef? FindByTabArg(string tab, string? arg)
    {
        var key = $"{tab}:{arg ?? ""}".ToLowerInvariant();
        var exact = All.FirstOrDefault(f => string.Equals(f.Id, key, StringComparison.OrdinalIgnoreCase));
        if (exact is not null) return exact;
        return All.FirstOrDefault(f => string.Equals(f.Tab, tab, StringComparison.OrdinalIgnoreCase));
    }
}

public static class DropAnythingAnalyzer
{
    private static readonly HashSet<string> ImageExts = new(StringComparer.OrdinalIgnoreCase) { ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif", ".heic", ".heif", ".avif", ".gif" };
    private static readonly HashSet<string> VideoExts = new(StringComparer.OrdinalIgnoreCase) { ".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".wmv", ".m4v", ".ts", ".mpg", ".mpeg", ".3gp" };
    private static readonly HashSet<string> AudioExts = new(StringComparer.OrdinalIgnoreCase) { ".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".aiff", ".aif" };
    private static readonly HashSet<string> OfficeExts = new(StringComparer.OrdinalIgnoreCase) { ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".odt", ".odp", ".ods", ".rtf" };
    private static readonly HashSet<string> ArchiveExts = new(StringComparer.OrdinalIgnoreCase) { ".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz" };
    private static readonly HashSet<string> DataTextExts = new(StringComparer.OrdinalIgnoreCase) { ".csv", ".tsv", ".json", ".yaml", ".yml", ".xml", ".svg", ".html", ".htm", ".md", ".txt", ".log", ".css", ".js" };

    public static string FormatBytes(long bytes)
    {
        if (bytes < 1024) return $"{bytes} B";
        string[] u = ["KB", "MB", "GB", "TB"];
        double v = bytes / 1024.0;
        int i = 0;
        while (v >= 1024 && i < u.Length - 1) { v /= 1024; i++; }
        return $"{(v >= 10 ? v.ToString("0.0") : v.ToString("0.00"))} {u[i]}";
    }

    public static string RelativeTime(DateTime utc)
    {
        var span = DateTime.UtcNow - utc;
        if (span.TotalSeconds < 60) return "just now";
        if (span.TotalMinutes < 60) return $"{(int)span.TotalMinutes}m ago";
        if (span.TotalHours < 24) return $"{(int)span.TotalHours}h ago";
        if (span.TotalDays < 30) return $"{(int)span.TotalDays}d ago";
        return utc.ToLocalTime().ToString("MMM d");
    }

    public static string? TryExtractUrlFromFile(string path)
    {
        if (!string.Equals(Path.GetExtension(path), ".url", StringComparison.OrdinalIgnoreCase)) return null;
        try
        {
            foreach (var line in File.ReadLines(path))
                if (line.StartsWith("URL=", StringComparison.OrdinalIgnoreCase))
                    return line[4..].Trim();
        }
        catch { }
        return null;
    }

    public static DropInspectionResult AnalyzeUrl(string rawUrl)
    {
        var url = rawUrl.Trim();
        var host = "Web";
        if (Uri.TryCreate(url, UriKind.Absolute, out var uri))
        {
            var h = uri.Host.ToLowerInvariant();
            if (h.StartsWith("www.")) h = h[4..];
            if (h.Contains("youtube.com") || h == "youtu.be") host = "YouTube";
            else if (h.Contains("instagram.com") || h == "instagr.am") host = "Instagram";
            else if (h == "x.com" || h.EndsWith("twitter.com") || h == "vxtwitter.com" || h == "fxtwitter.com") host = "Twitter / X";
            else if (h.Contains("tiktok.com")) host = "TikTok";
            else if (h.Contains("reddit.com") || h == "redd.it") host = "Reddit";
            else if (h.Contains("facebook.com") || h == "fb.watch" || h == "fb.com") host = "Facebook";
            else if (h.Contains("threads.net") || h == "threads.com") host = "Threads";
            else if (h.Contains("pinterest.com") || h == "pin.it") host = "Pinterest";
            else if (h.Contains("twitch.tv")) host = "Twitch";
            else if (h.Contains("soundcloud.com")) host = "SoundCloud";
            else if (h.Contains("bilibili.com") || h == "b23.tv") host = "Bilibili";
            else if (h.Contains("vimeo.com")) host = "Vimeo";
            else if (h.Contains("dailymotion.com") || h == "dai.ly") host = "Dailymotion";
            else if (h.Contains("bsky.app")) host = "Bluesky";
            else if (h.Contains("tumblr.com")) host = "Tumblr";
            else if (h.Contains("imgur.com")) host = "Imgur";
            else if (h.Contains("pixiv.net")) host = "Pixiv";
            else host = h;
        }

        return new DropInspectionResult
        {
            BadgeText = $"{host} URL detected",
            PrimaryName = url,
            MetaText = "Ready to download with Grappost",
            IsUrl = true,
            Url = url,
            Suggestions =
            [
                new() { Title = "Download Video", ToolLabel = "Grappost", Tab = "grappost", Arg = "single", AutoStart = false, IconUri = WidgetFeatureCatalog.GrappostIcon, IsPrimary = true },
                new() { Title = "Download Low-Res (360p)", ToolLabel = "Grappost", Tab = "grappost", Arg = "lowres", Quality = "360", IconUri = WidgetFeatureCatalog.GrappostIcon },
                new() { Title = "Download Lowest (144p/min)", ToolLabel = "Grappost", Tab = "grappost", Arg = "lowres", Quality = "144", IconUri = WidgetFeatureCatalog.GrappostIcon },
                new() { Title = "Download Audio Only", ToolLabel = "Grappost", Tab = "grappost", Arg = "audio", IconUri = WidgetFeatureCatalog.GrappostIcon },
                new() { Title = "Download Transcript (TXT)", ToolLabel = "Grappost", Tab = "grappost", Arg = "transcript", IconUri = WidgetFeatureCatalog.GrappostIcon },
                new() { Title = "All Post Media / Carousel", ToolLabel = "Grappost", Tab = "grappost", Arg = "post", IconUri = WidgetFeatureCatalog.GrappostIcon },
                new() { Title = "Generate Custom QR", ToolLabel = "Kyuer", Tab = "kyuer", Arg = "url", IconUri = WidgetFeatureCatalog.KyuerIcon }
            ]
        };
    }

    public static DropInspectionResult AnalyzeFiles(IEnumerable<string> rawPaths)
    {
        var files = rawPaths.Where(File.Exists).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
        if (files.Length == 1)
        {
            var shortcutUrl = TryExtractUrlFromFile(files[0]);
            if (!string.IsNullOrEmpty(shortcutUrl)) return AnalyzeUrl(shortcutUrl);
        }

        long totalBytes = 0;
        foreach (var f in files)
        {
            try { totalBytes += new FileInfo(f).Length; } catch { }
        }

        if (files.Length > 1)
        {
            var allImg = files.All(f => ImageExts.Contains(Path.GetExtension(f)));
            var allPdf = files.All(f => string.Equals(Path.GetExtension(f), ".pdf", StringComparison.OrdinalIgnoreCase));
            var allVid = files.All(f => VideoExts.Contains(Path.GetExtension(f)));
            var allAud = files.All(f => AudioExts.Contains(Path.GetExtension(f)));

            var badge = allImg ? $"{files.Length} Images detected"
                : allPdf ? $"{files.Length} PDFs detected"
                : allVid ? $"{files.Length} Videos detected"
                : allAud ? $"{files.Length} Audio files detected"
                : $"{files.Length} files detected";

            var actions = new List<DropActionSuggestion>();
            if (allPdf)
            {
                actions.Add(new() { Title = "Merge PDFs", ToolLabel = "Konvert", Tab = "konvert", Arg = "img-pdf", IconUri = WidgetFeatureCatalog.KonvertIcon, IsPrimary = true });
                actions.Add(new() { Title = "Compress PDFs", ToolLabel = "Kompress", Tab = "kompress", Arg = "docs", IconUri = WidgetFeatureCatalog.KompressIcon });
                actions.Add(new() { Title = "Pack to ZIP / XZ", ToolLabel = "Kompress", Tab = "kompress", Arg = "pack", IconUri = WidgetFeatureCatalog.KompressIcon });
            }
            else if (allImg)
            {
                actions.Add(new() { Title = "Compress Images", ToolLabel = "Kompress", Tab = "kompress", Arg = "balanced", IconUri = WidgetFeatureCatalog.KompressIcon, IsPrimary = true });
                actions.Add(new() { Title = "Remove Backgrounds (AI)", ToolLabel = "BgDel", Tab = "bgdel", Arg = "transparent", IconUri = WidgetFeatureCatalog.BgDelIcon });
                actions.Add(new() { Title = "Images → PDF / Merge", ToolLabel = "Konvert", Tab = "konvert", Arg = "img-pdf", IconUri = WidgetFeatureCatalog.KonvertIcon });
                actions.Add(new() { Title = "Contact Sheet Grid → PDF", ToolLabel = "Konvert", Tab = "konvert", Arg = "img-pdf", IconUri = WidgetFeatureCatalog.KonvertIcon });
                actions.Add(new() { Title = "Convert Format", ToolLabel = "Konvert", Tab = "konvert", Arg = "img-img", IconUri = WidgetFeatureCatalog.KonvertIcon });
                actions.Add(new() { Title = "Pack to ZIP", ToolLabel = "Kompress", Tab = "kompress", Arg = "pack", IconUri = WidgetFeatureCatalog.KompressIcon });
            }
            else
            {
                actions.Add(new() { Title = "Compress All", ToolLabel = "Kompress", Tab = "kompress", Arg = "balanced", IconUri = WidgetFeatureCatalog.KompressIcon, IsPrimary = true });
                actions.Add(new() { Title = "Pack to ZIP / XZ", ToolLabel = "Kompress", Tab = "kompress", Arg = "pack", IconUri = WidgetFeatureCatalog.KompressIcon });
                actions.Add(new() { Title = "Convert Files", ToolLabel = "Konvert", Tab = "konvert", Arg = "all", IconUri = WidgetFeatureCatalog.KonvertIcon });
            }

            return new DropInspectionResult
            {
                BadgeText = badge,
                PrimaryName = string.Join(", ", files.Take(2).Select(Path.GetFileName)) + (files.Length > 2 ? $" +{files.Length - 2}" : ""),
                MetaText = $"{files.Length} files · {FormatBytes(totalBytes)} total",
                Files = files,
                Suggestions = actions
            };
        }

        var path = files[0];
        var fi = new FileInfo(path);
        var ext = fi.Extension.ToLowerInvariant();
        var extLabel = string.IsNullOrEmpty(ext) ? "FILE" : ext.TrimStart('.').ToUpperInvariant();
        var meta = $"{extLabel} · {FormatBytes(fi.Length)}";

        if (ImageExts.Contains(ext))
        {
            return new DropInspectionResult
            {
                BadgeText = "Image detected",
                PrimaryName = fi.Name,
                MetaText = meta,
                PreviewImagePath = fi.FullName,
                Files = files,
                Suggestions =
                [
                    new() { Title = "Compress Image", ToolLabel = "Kompress", Tab = "kompress", Arg = "balanced", IconUri = WidgetFeatureCatalog.KompressIcon, IsPrimary = true },
                    new() { Title = "Crop / Edit Image", ToolLabel = "Edit", Tab = "edit", Arg = "crop", IconUri = WidgetFeatureCatalog.EditIcon },
                    new() { Title = "Remove Background", ToolLabel = "BgDel", Tab = "bgdel", Arg = "transparent", IconUri = WidgetFeatureCatalog.BgDelIcon },
                    new() { Title = "Sticker Outline / Shadow", ToolLabel = "BgDel", Tab = "bgdel", Arg = "sticker", IconUri = WidgetFeatureCatalog.BgDelIcon },
                    new() { Title = "Place on Slate / Pas Foto", ToolLabel = "Edit", Tab = "edit", Arg = "slate", IconUri = WidgetFeatureCatalog.EditIcon },
                    new() { Title = "Convert Format", ToolLabel = "Konvert", Tab = "konvert", Arg = "img-img", IconUri = WidgetFeatureCatalog.KonvertIcon },
                    new() { Title = "Extract Text / Palette / QR", ToolLabel = "Extrak", Tab = "extrak", Arg = "ocr", IconUri = WidgetFeatureCatalog.ExtrakIcon },
                    new() { Title = "Extract Signature (PNG)", ToolLabel = "Extrak", Tab = "extrak", Arg = "signature", IconUri = WidgetFeatureCatalog.ExtrakIcon },
                    new() { Title = "Use as QR Center Logo", ToolLabel = "Kyuer", Tab = "kyuer", Arg = "logo", IconUri = WidgetFeatureCatalog.KyuerIcon },
                    new() { Title = "Image → PDF", ToolLabel = "Konvert", Tab = "konvert", Arg = "img-pdf", IconUri = WidgetFeatureCatalog.KonvertIcon }
                ]
            };
        }

        if (VideoExts.Contains(ext))
        {
            return new DropInspectionResult
            {
                BadgeText = "Video detected",
                PrimaryName = fi.Name,
                MetaText = meta,
                Files = files,
                Suggestions =
                [
                    new() { Title = "Trim / Edit Video", ToolLabel = "Edit", Tab = "edit", Arg = "trim", IconUri = WidgetFeatureCatalog.EditIcon, IsPrimary = true },
                    new() { Title = "Speed / Reframe / Overlay", ToolLabel = "Edit", Tab = "edit", Arg = "reframe", IconUri = WidgetFeatureCatalog.EditIcon },
                    new() { Title = "Compress Video", ToolLabel = "Kompress", Tab = "kompress", Arg = "media", IconUri = WidgetFeatureCatalog.KompressIcon },
                    new() { Title = "Transcribe Video → Text", ToolLabel = "Extrak", Tab = "extrak", Arg = "transcribe", IconUri = WidgetFeatureCatalog.ExtrakIcon },
                    new() { Title = "Extract Audio (MP3)", ToolLabel = "Konvert", Tab = "konvert", Arg = "vid-aud", IconUri = WidgetFeatureCatalog.KonvertIcon },
                    new() { Title = "Convert Video", ToolLabel = "Konvert", Tab = "konvert", Arg = "vid-vid", IconUri = WidgetFeatureCatalog.KonvertIcon }
                ]
            };
        }

        if (AudioExts.Contains(ext))
        {
            return new DropInspectionResult
            {
                BadgeText = "Audio detected",
                PrimaryName = fi.Name,
                MetaText = meta,
                Files = files,
                Suggestions =
                [
                    new() { Title = "Trim / Volume / Speed", ToolLabel = "Edit", Tab = "edit", Arg = "volume", IconUri = WidgetFeatureCatalog.EditIcon, IsPrimary = true },
                    new() { Title = "Compress Audio", ToolLabel = "Kompress", Tab = "kompress", Arg = "media", IconUri = WidgetFeatureCatalog.KompressIcon },
                    new() { Title = "Transcribe Audio → Text", ToolLabel = "Extrak", Tab = "extrak", Arg = "transcribe", IconUri = WidgetFeatureCatalog.ExtrakIcon },
                    new() { Title = "Convert Audio", ToolLabel = "Konvert", Tab = "konvert", Arg = "aud-aud", IconUri = WidgetFeatureCatalog.KonvertIcon }
                ]
            };
        }

        if (ext == ".pdf")
        {
            return new DropInspectionResult
            {
                BadgeText = "PDF detected",
                PrimaryName = fi.Name,
                MetaText = meta,
                Files = files,
                Suggestions =
                [
                    new() { Title = "Split / Edit PDF", ToolLabel = "Edit", Tab = "edit", Arg = "extract", IconUri = WidgetFeatureCatalog.EditIcon, IsPrimary = true },
                    new() { Title = "Compress PDF", ToolLabel = "Kompress", Tab = "kompress", Arg = "docs", IconUri = WidgetFeatureCatalog.KompressIcon },
                    new() { Title = "Extract Images / Tables / Text", ToolLabel = "Extrak", Tab = "extrak", Arg = "assets", IconUri = WidgetFeatureCatalog.ExtrakIcon },
                    new() { Title = "PDF → Word / Image", ToolLabel = "Konvert", Tab = "konvert", Arg = "doc-pdf", IconUri = WidgetFeatureCatalog.KonvertIcon }
                ]
            };
        }

        if (OfficeExts.Contains(ext))
        {
            return new DropInspectionResult
            {
                BadgeText = "Office doc detected",
                PrimaryName = fi.Name,
                MetaText = meta,
                Files = files,
                Suggestions =
                [
                    new() { Title = "Convert to PDF", ToolLabel = "Konvert", Tab = "konvert", Arg = "doc-pdf", IconUri = WidgetFeatureCatalog.KonvertIcon, IsPrimary = true },
                    new() { Title = "Compress Office Doc", ToolLabel = "Kompress", Tab = "kompress", Arg = "docs", IconUri = WidgetFeatureCatalog.KompressIcon },
                    new() { Title = "Extract Media & Tables", ToolLabel = "Extrak", Tab = "extrak", Arg = "assets", IconUri = WidgetFeatureCatalog.ExtrakIcon },
                    new() { Title = "Pack to ZIP", ToolLabel = "Kompress", Tab = "kompress", Arg = "pack", IconUri = WidgetFeatureCatalog.KompressIcon }
                ]
            };
        }

        if (ArchiveExts.Contains(ext))
        {
            return new DropInspectionResult
            {
                BadgeText = "Archive detected",
                PrimaryName = fi.Name,
                MetaText = meta,
                Files = files,
                Suggestions =
                [
                    new() { Title = "Recompress Smaller", ToolLabel = "Kompress", Tab = "kompress", Arg = "strong", IconUri = WidgetFeatureCatalog.KompressIcon, IsPrimary = true },
                    new() { Title = "Convert Archive", ToolLabel = "Konvert", Tab = "konvert", Arg = "data-arc", IconUri = WidgetFeatureCatalog.KonvertIcon }
                ]
            };
        }

        if (DataTextExts.Contains(ext))
        {
            var dataSuggestions = new List<DropActionSuggestion>
            {
                new() { Title = "Edit Text / Format", ToolLabel = "Edit", Tab = "edit", Arg = "auto", IconUri = WidgetFeatureCatalog.EditIcon, IsPrimary = true },
                new() { Title = "Minify / Compress", ToolLabel = "Kompress", Tab = "kompress", Arg = "balanced", IconUri = WidgetFeatureCatalog.KompressIcon },
                new() { Title = "Convert Format", ToolLabel = "Konvert", Tab = "konvert", Arg = "data-arc", IconUri = WidgetFeatureCatalog.KonvertIcon }
            };
            if (ext == ".csv")
                dataSuggestions.Insert(0, new() { Title = "Batch Generate QRs (CSV)", ToolLabel = "Kyuer", Tab = "kyuer", Arg = "batch", IconUri = WidgetFeatureCatalog.KyuerIcon });
            return new DropInspectionResult
            {
                BadgeText = $"{extLabel} detected",
                PrimaryName = fi.Name,
                MetaText = meta,
                Files = files,
                Suggestions = dataSuggestions
            };
        }

        return new DropInspectionResult
        {
            BadgeText = "File detected",
            PrimaryName = fi.Name,
            MetaText = meta,
            Files = files,
            Suggestions =
            [
                new() { Title = "Compress / Pack Smaller", ToolLabel = "Kompress", Tab = "kompress", Arg = "balanced", IconUri = WidgetFeatureCatalog.KompressIcon, IsPrimary = true },
                new() { Title = "Pack to ZIP / XZ", ToolLabel = "Kompress", Tab = "kompress", Arg = "pack", IconUri = WidgetFeatureCatalog.KompressIcon },
                new() { Title = "Inspect Metadata & Hashes", ToolLabel = "Extrak", Tab = "extrak", Arg = "metadata", IconUri = WidgetFeatureCatalog.ExtrakIcon },
                new() { Title = "Open in Konvert", ToolLabel = "Konvert", Tab = "konvert", Arg = "all", IconUri = WidgetFeatureCatalog.KonvertIcon }
            ]
        };
    }
}
