using System.Drawing;
using System.IO;
using System.Windows;
using Microsoft.Win32;
using Utility.Models;
using WinForms = System.Windows.Forms;

namespace Utility.Services;

public sealed class StartupAndTrayService : IDisposable
{
    private const string RunKeyPath = @"Software\Microsoft\Windows\CurrentVersion\Run";
    private const string AppName = "UtilitySuite";

    private WinForms.NotifyIcon? _notifyIcon;
    private Icon? _icon;
    private WinForms.ToolStripMenuItem? _lockItem;
    private WinForms.ToolStripMenuItem? _pinItem;
    private bool _disposed;

    public event Action<string>? OpenTabRequested;
    public event Action? ShowWidgetRequested;
    public event Action? ToggleLockRequested;
    public event Action? TogglePinRequested;
    public event Action? SettingsRequested;
    public event Action? ExitRequested;

    public void InitializeTray(bool isLocked, bool isPinned, IReadOnlyCollection<string>? enabledApps = null)
    {
        if (_notifyIcon is not null) return;
        var allowed = enabledApps is null
            ? new HashSet<string>(AppModuleCatalog.AllIds, StringComparer.OrdinalIgnoreCase)
            : new HashSet<string>(enabledApps, StringComparer.OrdinalIgnoreCase);
        var defaultTab = AppModuleCatalog.AllIds.FirstOrDefault(id => allowed.Contains(id)) ?? "konvert";
        try
        {
            var streamInfo = System.Windows.Application.GetResourceStream(new Uri("pack://application:,,,/Assets/utility.ico"));
            if (streamInfo is not null)
            {
                using var s = streamInfo.Stream;
                _icon = new Icon(s);
            }
        }
        catch { }

        var menu = new WinForms.ContextMenuStrip();
        var enabledNames = new List<string>();
        foreach (var mod in AppModuleCatalog.All)
        {
            if (!allowed.Contains(mod.Id)) continue;
            var id = mod.Id;
            menu.Items.Add($"Open {mod.DisplayName}", null, (_, _) => OpenTabRequested?.Invoke(id));
            enabledNames.Add(mod.DisplayName);
        }
        menu.Items.Add(new WinForms.ToolStripSeparator());
        menu.Items.Add("Show Desktop Widget", null, (_, _) => ShowWidgetRequested?.Invoke());
        _pinItem = new WinForms.ToolStripMenuItem("Pin Widget to Desktop", null, (_, _) => TogglePinRequested?.Invoke()) { Checked = isPinned };
        _lockItem = new WinForms.ToolStripMenuItem("Lock Widget Position", null, (_, _) => ToggleLockRequested?.Invoke()) { Checked = isLocked };
        menu.Items.Add(_pinItem);
        menu.Items.Add(_lockItem);
        menu.Items.Add(new WinForms.ToolStripSeparator());
        menu.Items.Add("Settings", null, (_, _) => SettingsRequested?.Invoke());
        menu.Items.Add("Exit Utility", null, (_, _) => ExitRequested?.Invoke());

        var tipText = $"Utility ({string.Join(", ", enabledNames)})";
        if (tipText.Length > 63) tipText = tipText[..60] + "...";
        _notifyIcon = new WinForms.NotifyIcon
        {
            Icon = _icon ?? SystemIcons.Application,
            Text = tipText,
            Visible = true,
            ContextMenuStrip = menu
        };
        _notifyIcon.DoubleClick += (_, _) => OpenTabRequested?.Invoke(defaultTab);
    }

    public void UpdateStates(bool isLocked, bool isPinned)
    {
        if (_lockItem is not null) _lockItem.Checked = isLocked;
        if (_pinItem is not null) _pinItem.Checked = isPinned;
    }

    public static void SetAutoStart(bool enabled)
    {
        try
        {
            using var key = Registry.CurrentUser.OpenSubKey(RunKeyPath, writable: true);
            if (key is null) return;
            if (enabled)
            {
                var exe = Environment.ProcessPath;
                if (!string.IsNullOrWhiteSpace(exe))
                    key.SetValue(AppName, $"\"{exe}\" --widget-only");
            }
            else
            {
                key.DeleteValue(AppName, throwOnMissingValue: false);
            }

            using var approved = Registry.CurrentUser.CreateSubKey(@"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run");
            if (approved is not null)
            {
                if (enabled)
                    approved.SetValue(AppName, new byte[] { 0x02, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0 }, RegistryValueKind.Binary);
                else
                    approved.DeleteValue(AppName, throwOnMissingValue: false);
            }
        }
        catch { }
    }

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true;
        if (_notifyIcon is not null)
        {
            _notifyIcon.Visible = false;
            _notifyIcon.Dispose();
            _notifyIcon = null;
        }
        _icon?.Dispose();
        _icon = null;
    }
}
