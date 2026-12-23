using System.IO;
using System.Windows;
using System.Windows.Media.Imaging;
using Windows.Graphics.Imaging;
using Windows.Media.Ocr;
using Windows.Storage.Streams;

namespace Utility.Services;

public static class WinOcrService
{
    public static string GetStatusText()
    {
        try
        {
            var langs = OcrEngine.AvailableRecognizerLanguages;
            if (langs.Count == 0) return "No Windows OCR language pack installed";
            return $"Windows OCR: {string.Join(", ", langs.Select(l => l.LanguageTag))}";
        }
        catch (Exception ex)
        {
            return $"Windows OCR unavailable: {ex.Message}";
        }
    }

    public static async Task<string> RecognizeImageAsync(string imagePath, Rect? normalizedCrop = null)
    {
        if (!File.Exists(imagePath))
            throw new FileNotFoundException("Image file not found.", imagePath);

        var engine = OcrEngine.TryCreateFromUserProfileLanguages();
        if (engine is null)
        {
            var lang = OcrEngine.AvailableRecognizerLanguages.FirstOrDefault();
            if (lang is not null) engine = OcrEngine.TryCreateFromLanguage(lang);
        }

        if (engine is null)
            throw new InvalidOperationException("No Windows OCR language pack is installed on this PC.");

        var src = new BitmapImage();
        src.BeginInit();
        src.CacheOption = BitmapCacheOption.OnLoad;
        src.UriSource = new Uri(imagePath);
        src.EndInit();
        src.Freeze();

        BitmapSource target = src;
        if (normalizedCrop is { Width: > 0.01, Height: > 0.01 } crop)
        {
            int x = Math.Clamp((int)Math.Round(crop.X * src.PixelWidth), 0, Math.Max(0, src.PixelWidth - 1));
            int y = Math.Clamp((int)Math.Round(crop.Y * src.PixelHeight), 0, Math.Max(0, src.PixelHeight - 1));
            int w = Math.Clamp((int)Math.Round(crop.Width * src.PixelWidth), 1, Math.Max(1, src.PixelWidth - x));
            int h = Math.Clamp((int)Math.Round(crop.Height * src.PixelHeight), 1, Math.Max(1, src.PixelHeight - y));
            var cropped = new CroppedBitmap(src, new Int32Rect(x, y, w, h));
            cropped.Freeze();
            target = cropped;
        }

        // Upscale tiny selections for cleaner OCR accuracy
        if (target.PixelWidth < 360 || target.PixelHeight < 120)
        {
            double scale = Math.Min(3.0, Math.Max(360.0 / Math.Max(1, target.PixelWidth), 120.0 / Math.Max(1, target.PixelHeight)));
            var scaled = new TransformedBitmap(target, new System.Windows.Media.ScaleTransform(scale, scale));
            scaled.Freeze();
            target = scaled;
        }

        byte[] pngBytes;
        using (var ms = new MemoryStream())
        {
            var encoder = new PngBitmapEncoder();
            encoder.Frames.Add(System.Windows.Media.Imaging.BitmapFrame.Create(target));
            encoder.Save(ms);
            pngBytes = ms.ToArray();
        }

        using var ras = new InMemoryRandomAccessStream();
        using (var writer = new DataWriter(ras.GetOutputStreamAt(0)))
        {
            writer.WriteBytes(pngBytes);
            await writer.StoreAsync();
            await writer.FlushAsync();
            writer.DetachStream();
        }
        ras.Seek(0);

        var decoder = await Windows.Graphics.Imaging.BitmapDecoder.CreateAsync(ras);
        using var softwareBitmap = await decoder.GetSoftwareBitmapAsync(BitmapPixelFormat.Bgra8, BitmapAlphaMode.Premultiplied);
        var result = await engine.RecognizeAsync(softwareBitmap);

        return string.Join(Environment.NewLine, result.Lines.Select(l => l.Text));
    }
}
