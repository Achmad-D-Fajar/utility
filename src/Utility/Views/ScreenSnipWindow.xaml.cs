using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using WinForms = System.Windows.Forms;

namespace Utility.Views;

public enum SnipMode
{
    Region,
    ColorPicker
}

public partial class ScreenSnipWindow : Window
{
    private readonly SnipMode _mode;
    private readonly Bitmap _screenBmp;
    private readonly Rectangle _virtualBounds;
    private readonly string _hintText;

    private System.Windows.Point _dragStart;
    private bool _isDragging;
    private double _dpiX = 1.0;
    private double _dpiY = 1.0;

    public string? CapturedImagePath { get; private set; }
    public System.Windows.Media.Color PickedColor { get; private set; }

    [DllImport("gdi32.dll")]
    private static extern bool DeleteObject(IntPtr hObject);

    public ScreenSnipWindow(SnipMode mode, string? hintText = null)
    {
        _mode = mode;
        _hintText = hintText ?? (mode == SnipMode.ColorPicker
            ? "Click any pixel to copy color · Right-click or Esc to cancel"
            : "Drag to select region · Right-click or Esc to cancel");

        _virtualBounds = WinForms.SystemInformation.VirtualScreen;
        _screenBmp = new Bitmap(_virtualBounds.Width, _virtualBounds.Height, System.Drawing.Imaging.PixelFormat.Format32bppArgb);
        using (var g = Graphics.FromImage(_screenBmp))
        {
            g.CopyFromScreen(_virtualBounds.Left, _virtualBounds.Top, 0, 0, new System.Drawing.Size(_virtualBounds.Width, _virtualBounds.Height), CopyPixelOperation.SourceCopy);
        }

        InitializeComponent();
        HintPillText.Text = _hintText;
        ScrimRect.Visibility = _mode == SnipMode.Region ? Visibility.Visible : Visibility.Collapsed;
        LoupeCard.Visibility = _mode == SnipMode.ColorPicker ? Visibility.Visible : Visibility.Collapsed;

        SourceInitialized += (_, _) => PositionOnVirtualScreen();
        Loaded += (_, _) =>
        {
            var dpi = VisualTreeHelper.GetDpi(this);
            _dpiX = dpi.DpiScaleX;
            _dpiY = dpi.DpiScaleY;
            PositionOnVirtualScreen();
            Canvas.SetLeft(HintPill, Math.Max(16, (Width - 360) / 2.0));
            Focus();
        };
        Closed += (_, _) => _screenBmp.Dispose();
    }

    private void PositionOnVirtualScreen()
    {
        Left = _virtualBounds.Left / _dpiX;
        Top = _virtualBounds.Top / _dpiY;
        Width = _virtualBounds.Width / _dpiX;
        Height = _virtualBounds.Height / _dpiY;

        ScreenImage.Width = Width;
        ScreenImage.Height = Height;
        ScrimRect.Width = Width;
        ScrimRect.Height = Height;

        var hBmp = _screenBmp.GetHbitmap();
        try
        {
            var src = Imaging.CreateBitmapSourceFromHBitmap(hBmp, IntPtr.Zero, Int32Rect.Empty, BitmapSizeOptions.FromEmptyOptions());
            src.Freeze();
            ScreenImage.Source = src;
        }
        finally
        {
            DeleteObject(hBmp);
        }
    }

    private (int px, int py) ToBitmapPixel(System.Windows.Point dip)
    {
        int px = Math.Clamp((int)Math.Round(dip.X * _dpiX), 0, _screenBmp.Width - 1);
        int py = Math.Clamp((int)Math.Round(dip.Y * _dpiY), 0, _screenBmp.Height - 1);
        return (px, py);
    }

    private void UpdateLoupe(System.Windows.Point dip)
    {
        var (px, py) = ToBitmapPixel(dip);
        var c = _screenBmp.GetPixel(px, py);
        var mediaCol = System.Windows.Media.Color.FromRgb(c.R, c.G, c.B);
        LoupeSwatch.Background = new SolidColorBrush(mediaCol);
        LoupeHexText.Text = $"#{c.R:X2}{c.G:X2}{c.B:X2}";
        LoupeRgbText.Text = $"{c.R}, {c.G}, {c.B}";

        const int half = 4; // 9x9 patch
        using var patch = new Bitmap(9, 9, System.Drawing.Imaging.PixelFormat.Format32bppArgb);
        for (int dy = -half; dy <= half; dy++)
        {
            for (int dx = -half; dx <= half; dx++)
            {
                int sx = Math.Clamp(px + dx, 0, _screenBmp.Width - 1);
                int sy = Math.Clamp(py + dy, 0, _screenBmp.Height - 1);
                patch.SetPixel(dx + half, dy + half, _screenBmp.GetPixel(sx, sy));
            }
        }
        var hBmp = patch.GetHbitmap();
        try
        {
            var src = Imaging.CreateBitmapSourceFromHBitmap(hBmp, IntPtr.Zero, Int32Rect.Empty, BitmapSizeOptions.FromEmptyOptions());
            src.Freeze();
            LoupeImage.Source = src;
        }
        finally
        {
            DeleteObject(hBmp);
        }

        double lx = dip.X + 18;
        double ly = dip.Y + 18;
        if (lx + 120 > Width) lx = dip.X - 128;
        if (ly + 145 > Height) ly = dip.Y - 148;
        Canvas.SetLeft(LoupeCard, lx);
        Canvas.SetTop(LoupeCard, ly);
    }

    private void Overlay_MouseLeftButtonDown(object sender, MouseButtonEventArgs e)
    {
        var pt = e.GetPosition(RootCanvas);
        if (_mode == SnipMode.ColorPicker)
        {
            var (px, py) = ToBitmapPixel(pt);
            var c = _screenBmp.GetPixel(px, py);
            PickedColor = System.Windows.Media.Color.FromRgb(c.R, c.G, c.B);
            try { System.Windows.Clipboard.SetText($"#{c.R:X2}{c.G:X2}{c.B:X2}"); } catch { }
            DialogResult = true;
            Close();
            return;
        }

        _dragStart = pt;
        _isDragging = true;
        RootCanvas.CaptureMouse();
        SelectionRect.Visibility = Visibility.Visible;
        SizeBadge.Visibility = Visibility.Visible;
        Canvas.SetLeft(SelectionRect, pt.X);
        Canvas.SetTop(SelectionRect, pt.Y);
        SelectionRect.Width = 0;
        SelectionRect.Height = 0;
    }

    private void Overlay_MouseMove(object sender, System.Windows.Input.MouseEventArgs e)
    {
        var pt = e.GetPosition(RootCanvas);
        if (_mode == SnipMode.ColorPicker)
        {
            UpdateLoupe(pt);
            return;
        }
        if (!_isDragging) return;

        double x = Math.Min(_dragStart.X, pt.X);
        double y = Math.Min(_dragStart.Y, pt.Y);
        double w = Math.Abs(pt.X - _dragStart.X);
        double h = Math.Abs(pt.Y - _dragStart.Y);
        Canvas.SetLeft(SelectionRect, x);
        Canvas.SetTop(SelectionRect, y);
        SelectionRect.Width = w;
        SelectionRect.Height = h;

        int pw = (int)Math.Round(w * _dpiX);
        int ph = (int)Math.Round(h * _dpiY);
        SizeBadgeText.Text = $"{pw} × {ph}";
        Canvas.SetLeft(SizeBadge, x);
        Canvas.SetTop(SizeBadge, Math.Max(4, y - 24));
    }

    private void Overlay_MouseLeftButtonUp(object sender, MouseButtonEventArgs e)
    {
        if (!_isDragging || _mode != SnipMode.Region) return;
        _isDragging = false;
        RootCanvas.ReleaseMouseCapture();

        var pt = e.GetPosition(RootCanvas);
        var (x0, y0) = ToBitmapPixel(new System.Windows.Point(Math.Min(_dragStart.X, pt.X), Math.Min(_dragStart.Y, pt.Y)));
        var (x1, y1) = ToBitmapPixel(new System.Windows.Point(Math.Max(_dragStart.X, pt.X), Math.Max(_dragStart.Y, pt.Y)));
        int w = x1 - x0;
        int h = y1 - y0;
        if (w < 6 || h < 6)
        {
            DialogResult = false;
            Close();
            return;
        }

        var dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Utility", "snips");
        Directory.CreateDirectory(dir);
        var outPath = Path.Combine(dir, $"snip_{DateTime.Now:yyyyMMdd_HHmmss_fff}.png");

        using var cropped = _screenBmp.Clone(new Rectangle(x0, y0, w, h), System.Drawing.Imaging.PixelFormat.Format32bppArgb);
        cropped.Save(outPath, ImageFormat.Png);
        CapturedImagePath = outPath;
        DialogResult = true;
        Close();
    }

    private void Overlay_MouseRightButtonDown(object sender, MouseButtonEventArgs e)
    {
        DialogResult = false;
        Close();
    }

    private void Overlay_KeyDown(object sender, System.Windows.Input.KeyEventArgs e)
    {
        if (e.Key == Key.Escape)
        {
            DialogResult = false;
            Close();
        }
    }
}
