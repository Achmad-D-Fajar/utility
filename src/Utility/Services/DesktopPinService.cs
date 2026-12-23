using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;
using System.Windows.Threading;

namespace Utility.Services;

public sealed class DesktopPinService : IDisposable
{
    private const int GwlExStyle = -20;
    private const int GwlHwndParent = -8;
    private const int WsExToolWindow = 0x00000080;
    private const int WsExAppWindow = 0x00040000;
    private const int WmWindowPosChanging = 0x0046;
    private const uint SwpNoSize = 0x0001;
    private const uint SwpNoMove = 0x0002;
    private const uint SwpNoActivate = 0x0010;
    private const int DwmwaWindowCornerPreference = 33;
    private const int DwmwcpDoNotRound = 1;
    private const int DwmwaBorderColor = 34;
    private const uint DwmwaColorNone = 0xFFFFFFFEu;
    private static readonly IntPtr HwndBottom = new(1);
    private static readonly IntPtr HwndTop = IntPtr.Zero;

    private readonly Window _window;
    private readonly uint _taskbarCreatedMsg = RegisterWindowMessage("TaskbarCreated");
    private HwndSource? _hwndSource;
    private DispatcherTimer? _repinTimer;
    private bool _isPinnedToDesktop = true;
    private bool _disposed;

    public DesktopPinService(Window window) => _window = window;

    public void Initialize(bool pinToDesktop)
    {
        _isPinnedToDesktop = pinToDesktop;
        var hwnd = new WindowInteropHelper(_window).Handle;
        if (hwnd == IntPtr.Zero) return;

        var exStyle = GetWindowLongPtr(hwnd, GwlExStyle).ToInt64();
        exStyle |= WsExToolWindow;
        exStyle &= ~WsExAppWindow;
        SetWindowLongPtr(hwnd, GwlExStyle, new IntPtr(exStyle));

        _hwndSource = HwndSource.FromHwnd(hwnd);
        _hwndSource?.AddHook(WndProc);

        ApplyDwmRetroFrame(hwnd);
        ApplyPinMode(pinToDesktop);

        if (pinToDesktop)
        {
            _repinTimer?.Stop();
            _repinTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(2.5) };
            _repinTimer.Tick += (_, _) =>
            {
                _repinTimer?.Stop();
                if (!_disposed && _isPinnedToDesktop)
                    ApplyPinMode(true);
            };
            _repinTimer.Start();
        }
    }

    public static void ApplyDwmRetroFrame(Window window)
    {
        var hwnd = new WindowInteropHelper(window).Handle;
        if (hwnd != IntPtr.Zero) ApplyDwmRetroFrame(hwnd);
    }

    private static void ApplyDwmRetroFrame(IntPtr hwnd)
    {
        try
        {
            var cornerPreference = DwmwcpDoNotRound;
            _ = DwmSetWindowAttribute(hwnd, DwmwaWindowCornerPreference, ref cornerPreference, sizeof(int));
            var borderColor = DwmwaColorNone;
            _ = DwmSetWindowAttribute(hwnd, DwmwaBorderColor, ref borderColor, sizeof(uint));
        }
        catch { }
    }

    public void ApplyPinMode(bool pinToDesktop)
    {
        _isPinnedToDesktop = pinToDesktop;
        var hwnd = new WindowInteropHelper(_window).Handle;
        if (hwnd == IntPtr.Zero) return;

        if (pinToDesktop)
        {
            var shellHost = FindDesktopShellHost();
            if (shellHost != IntPtr.Zero) SetWindowLongPtr(hwnd, GwlHwndParent, shellHost);
            SetWindowPos(hwnd, HwndBottom, 0, 0, 0, 0, SwpNoMove | SwpNoSize | SwpNoActivate);
        }
        else
        {
            SetWindowLongPtr(hwnd, GwlHwndParent, IntPtr.Zero);
            SetWindowPos(hwnd, HwndTop, 0, 0, 0, 0, SwpNoMove | SwpNoSize | SwpNoActivate);
        }
    }

    public void ClampToVirtualScreen()
    {
        var vLeft = SystemParameters.VirtualScreenLeft;
        var vTop = SystemParameters.VirtualScreenTop;
        var vWidth = SystemParameters.VirtualScreenWidth;
        var vHeight = SystemParameters.VirtualScreenHeight;

        _window.Width = Math.Clamp(_window.Width, 210, Math.Max(260, vWidth));
        _window.Height = Math.Clamp(_window.Height, 280, Math.Max(360, vHeight));

        var maxLeft = vLeft + vWidth - _window.Width;
        var maxTop = vTop + vHeight - _window.Height;

        _window.Left = double.IsNaN(_window.Left) ? vLeft + 40 : Math.Clamp(_window.Left, vLeft, Math.Max(vLeft, maxLeft));
        _window.Top = double.IsNaN(_window.Top) ? vTop + 60 : Math.Clamp(_window.Top, vTop, Math.Max(vTop, maxTop));
    }

    private IntPtr WndProc(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam, ref bool handled)
    {
        if (msg == WmWindowPosChanging && _isPinnedToDesktop && lParam != IntPtr.Zero)
        {
            var pos = Marshal.PtrToStructure<WindowPos>(lParam);
            pos.hwndInsertAfter = HwndBottom;
            Marshal.StructureToPtr(pos, lParam, false);
        }
        else if (_taskbarCreatedMsg != 0 && msg == (int)_taskbarCreatedMsg && _isPinnedToDesktop)
        {
            ApplyPinMode(true);
        }
        return IntPtr.Zero;
    }

    private static IntPtr FindDesktopShellHost()
    {
        var progman = FindWindow("Progman", null);
        if (progman != IntPtr.Zero && FindWindowEx(progman, IntPtr.Zero, "SHELLDLL_DefView", null) != IntPtr.Zero)
            return progman;

        IntPtr found = IntPtr.Zero;
        EnumWindows((topHandle, _) =>
        {
            if (FindWindowEx(topHandle, IntPtr.Zero, "SHELLDLL_DefView", null) != IntPtr.Zero)
            {
                found = topHandle;
                return false;
            }
            return true;
        }, IntPtr.Zero);
        return found != IntPtr.Zero ? found : progman;
    }

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true;
        _repinTimer?.Stop();
        _repinTimer = null;
        _hwndSource?.RemoveHook(WndProc);
        _hwndSource = null;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct WindowPos { public IntPtr hwnd, hwndInsertAfter; public int x, y, cx, cy; public uint flags; }
    private delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern uint RegisterWindowMessage(string lpString);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern IntPtr FindWindow(string? lpClassName, string? lpWindowName);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern IntPtr FindWindowEx(IntPtr hwndParent, IntPtr hwndChildAfter, string? lpszClass, string? lpszWindow);
    [DllImport("user32.dll")] private static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);
    [DllImport("dwmapi.dll")] private static extern int DwmSetWindowAttribute(IntPtr hwnd, int dwAttribute, ref int pvAttribute, int cbAttribute);
    [DllImport("dwmapi.dll")] private static extern int DwmSetWindowAttribute(IntPtr hwnd, int dwAttribute, ref uint pvAttribute, int cbAttribute);
    [DllImport("user32.dll", EntryPoint = "GetWindowLongPtrW")] private static extern IntPtr GetWindowLongPtr64(IntPtr hWnd, int nIndex);
    [DllImport("user32.dll", EntryPoint = "GetWindowLongW")] private static extern int GetWindowLong32(IntPtr hWnd, int nIndex);
    [DllImport("user32.dll", EntryPoint = "SetWindowLongPtrW")] private static extern IntPtr SetWindowLongPtr64(IntPtr hWnd, int nIndex, IntPtr dwNewLong);
    [DllImport("user32.dll", EntryPoint = "SetWindowLongW")] private static extern int SetWindowLong32(IntPtr hWnd, int nIndex, int dwNewLong);
    private static IntPtr GetWindowLongPtr(IntPtr hWnd, int nIndex) => IntPtr.Size == 8 ? GetWindowLongPtr64(hWnd, nIndex) : new IntPtr(GetWindowLong32(hWnd, nIndex));
    private static IntPtr SetWindowLongPtr(IntPtr hWnd, int nIndex, IntPtr value) => IntPtr.Size == 8 ? SetWindowLongPtr64(hWnd, nIndex, value) : new IntPtr(SetWindowLong32(hWnd, nIndex, value.ToInt32()));
}
