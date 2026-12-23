using System.IO;
using System.Text.Json;
using System.Threading;
using System.Windows;
using System.Windows.Threading;
using Utility.Models;
using Utility.Services;
using Utility.Views;

namespace Utility;

public partial class App : System.Windows.Application
{
    private const string MutexName = "Global\\UtilitySuite_SingleInstance_Mutex";
    private const string WakeEventName = "Global\\UtilitySuite_Wake_Event";
    private static readonly string IpcFilePath = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Utility", "ipc-command.json");

    private Mutex? _mutex;
    private EventWaitHandle? _wakeEvent;
    private RegisteredWaitHandle? _wakeReg;
    private RetroThemeService? _themeService;
    private StartupAndTrayService? _trayService;
    private DesktopWidgetWindow? _widget;
    private MainWindow? _main;
    private AppLaunchProfile? _profile;

    private static void LogCrash(string source, Exception? ex)
    {
        try
        {
            var dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Utility");
            Directory.CreateDirectory(dir);
            var logPath = Path.Combine(dir, "crash.log");
            var entry = $"[{DateTime.Now:yyyy-MM-dd HH:mm:ss.fff}] ({source}){Environment.NewLine}{ex}{Environment.NewLine}{new string('-', 60)}{Environment.NewLine}";
            File.AppendAllText(logPath, entry);
        }
        catch { }
    }

    protected override void OnStartup(StartupEventArgs e)
    {
        DispatcherUnhandledException += (_, args) =>
        {
            LogCrash("DispatcherUnhandledException", args.Exception);
            System.Windows.MessageBox.Show(
                $"Utility encountered an unexpected error:\n\n{args.Exception.Message}\n\nDetails were saved to %LocalAppData%\\Utility\\crash.log",
                "Utility Error",
                MessageBoxButton.OK,
                MessageBoxImage.Error);
            args.Handled = true;
            Shutdown(1);
        };
        AppDomain.CurrentDomain.UnhandledException += (_, args) =>
        {
            LogCrash("AppDomain.UnhandledException", args.ExceptionObject as Exception);
        };
        SessionEnding += (_, _) => ExitAll();

        base.OnStartup(e);
        var projectRoot = new PythonBridge().ProjectRoot;
        _profile = AppModuleCatalog.ResolveProfile(e.Args, projectRoot);

        var mutexName = _profile.IsStandaloneSingleApp
            ? $"Global\\UtilitySuite_Only_{_profile.EnabledApps[0]}"
            : MutexName;
        var wakeEventName = _profile.IsStandaloneSingleApp
            ? $"Global\\UtilitySuite_Wake_Only_{_profile.EnabledApps[0]}"
            : WakeEventName;

        _mutex = new Mutex(true, mutexName, out var isFirst);
        if (!isFirst)
        {
            TryWriteIpcArgs(e.Args);
            try { using var ev = EventWaitHandle.OpenExisting(wakeEventName); ev.Set(); } catch { }
            Shutdown();
            return;
        }

        _wakeEvent = new EventWaitHandle(false, EventResetMode.AutoReset, wakeEventName);
        _wakeReg = ThreadPool.RegisterWaitForSingleObject(_wakeEvent, (_, _) =>
        {
            Dispatcher.BeginInvoke(HandleIpcOrWake);
        }, null, -1, false);

        var configService = new UtilityConfigService();
        var config = configService.Load();
        _themeService = new RetroThemeService(configService.AppDataDir, config.ThemeName);
        _themeService.ApplyTheme(config.ThemeName);

        _main = new MainWindow(configService, config, _themeService, _profile);

        if (!_profile.EnableWidget)
        {
            _main.Closed += (_, _) => Shutdown();
            _main.Show();
            _main.Activate();
            return;
        }

        if (config.ExplorerContextMenuEnabled)
            ExplorerContextMenuService.SetEnabled(true, _profile.EnabledApps);
        StartupAndTrayService.SetAutoStart(config.AutoStartWithWindows);

        _widget = new DesktopWidgetWindow(configService, config, _profile.EnabledSet);

        _widget.FeatureRequested += (tab, arg) =>
        {
            if (string.Equals(tab, "extrak", StringComparison.OrdinalIgnoreCase) && arg is not null && arg.StartsWith("snip-", StringComparison.OrdinalIgnoreCase))
                _main.TriggerScreenSnip(arg);
            else
                OpenMainTab(tab, arg);
        };
        _widget.FilesDroppedOnFeature += async (tab, files, arg) => await _main.HandleDroppedFilesAsync(tab, files, arg);
        _widget.UrlActionRequested += (url, mode, autoStart, quality) => _main.HandleDroppedUrl(url, mode, autoStart, quality);
        _widget.PipelineRequested += async (pid, files) => await _main.RunPipelineAsync(pid, files);
        _widget.QuickLauncherRequested += OpenQuickLauncher;
        _widget.SettingsRequested += () => _main.OpenSettings();
        _widget.ExitRequested += ExitAll;

        _main.QuickLauncherRequested += OpenQuickLauncher;
        _main.ExitRequested += ExitAll;

        _main.FileProcessed += (path, tool) => _widget.RecordRecentFile(path, tool);
        _main.ShowWidgetRequested += () => { _widget.Show(); };
        _main.WidgetConfigChanged += () =>
        {
            _widget.SyncStateFromConfig();
            _trayService?.UpdateStates(config.WidgetLockPosition, config.WidgetPinToDesktop);
        };

        _trayService = new StartupAndTrayService();
        _trayService.InitializeTray(config.WidgetLockPosition, config.WidgetPinToDesktop, _profile.EnabledApps);
        _trayService.OpenTabRequested += tab => Dispatcher.BeginInvoke(() => OpenMainTab(tab, null));
        _trayService.ShowWidgetRequested += () => Dispatcher.BeginInvoke(() => _widget.Show());
        _trayService.ToggleLockRequested += () => Dispatcher.BeginInvoke(() =>
        {
            config.WidgetLockPosition = !config.WidgetLockPosition;
            configService.Save(config);
            _widget.SyncStateFromConfig();
            _trayService.UpdateStates(config.WidgetLockPosition, config.WidgetPinToDesktop);
        });
        _trayService.TogglePinRequested += () => Dispatcher.BeginInvoke(() =>
        {
            config.WidgetPinToDesktop = !config.WidgetPinToDesktop;
            configService.Save(config);
            _widget.SyncStateFromConfig();
            _trayService.UpdateStates(config.WidgetLockPosition, config.WidgetPinToDesktop);
        });
        _trayService.SettingsRequested += () => Dispatcher.BeginInvoke(() => _main.OpenSettings());
        _trayService.ExitRequested += () => Dispatcher.BeginInvoke(ExitAll);

        _widget.Show();
        var handledArgs = HandleStartupArgs(e.Args);
        var widgetOnly = e.Args.Any(a => string.Equals(a, "--widget-only", StringComparison.OrdinalIgnoreCase));
        if (!widgetOnly && !handledArgs)
        {
            var tabIdx = Array.FindIndex(e.Args, a => string.Equals(a, "--tab", StringComparison.OrdinalIgnoreCase));
            if (tabIdx >= 0 && tabIdx + 1 < e.Args.Length)
                _main.SwitchToTab(e.Args[tabIdx + 1], null);
            _main.Show();
            _main.Activate();
        }
    }

    private static void TryWriteIpcArgs(string[] args)
    {
        if (args.Length == 0) return;
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(IpcFilePath)!);
            File.WriteAllText(IpcFilePath, JsonSerializer.Serialize(args));
        }
        catch { }
    }

    private void HandleIpcOrWake()
    {
        try
        {
            if (File.Exists(IpcFilePath))
            {
                var json = File.ReadAllText(IpcFilePath);
                File.Delete(IpcFilePath);
                var args = JsonSerializer.Deserialize<string[]>(json);
                if (args is { Length: > 0 } && HandleStartupArgs(args))
                    return;
            }
        }
        catch { }
        OpenMainTab(null, null);
    }

    private bool HandleStartupArgs(string[] args)
    {
        if (args.Length == 0 || _widget is null || _main is null) return false;

        var dropIdx = Array.FindIndex(args, a => string.Equals(a, "--drop", StringComparison.OrdinalIgnoreCase));
        if (dropIdx >= 0 && dropIdx + 1 < args.Length)
        {
            var target = args[dropIdx + 1];
            if (File.Exists(target) || Directory.Exists(target))
            {
                _widget.InspectExternalFiles([target]);
                return true;
            }
        }

        var openIdx = Array.FindIndex(args, a => string.Equals(a, "--open", StringComparison.OrdinalIgnoreCase));
        if (openIdx >= 0 && openIdx + 2 < args.Length)
        {
            var tab = args[openIdx + 1];
            var target = args[openIdx + 2];
            if (File.Exists(target) || Directory.Exists(target))
            {
                _ = _main.HandleDroppedFilesAsync(tab, [target], null);
                return true;
            }
        }

        return false;
    }

    private async void OpenQuickLauncher()
    {
        if (_widget is null || _main is null) return;
        var owner = _main.IsActive ? (Window)_main : _widget;
        var win = new QuickLauncherWindow(_widget.WorkspaceState, _profile?.EnabledSet) { Owner = owner };
        if (win.ShowDialog() != true || win.SelectedAction is null) return;

        var act = win.SelectedAction;
        if (act.Kind == "pipeline")
        {
            await _main.RunPipelineAsync(act.Id, null);
        }
        else if (act.Kind == "file")
        {
            if (File.Exists(act.FilePath) || Directory.Exists(act.FilePath))
                _widget.InspectExternalFiles([act.FilePath]);
        }
        else
        {
            _widget.RecordRecentTool(act.Id);
            if (string.Equals(act.Tab, "extrak", StringComparison.OrdinalIgnoreCase) && act.Arg is not null && act.Arg.StartsWith("snip-", StringComparison.OrdinalIgnoreCase))
                _main.TriggerScreenSnip(act.Arg);
            else
                OpenMainTab(act.Tab, act.Arg);
        }
    }

    private void OpenMainTab(string? tab, string? arg)
    {
        if (_main is null) return;
        if (!string.IsNullOrWhiteSpace(tab)) _main.SwitchToTab(tab, arg);
        _main.Show();
        if (_main.WindowState == WindowState.Minimized) _main.WindowState = WindowState.Normal;
        _main.Activate();
    }

    private void ExitAll()
    {
        _main?.ForceClose();
        _widget?.Close();
        Shutdown();
    }

    protected override void OnExit(ExitEventArgs e)
    {
        _wakeReg?.Unregister(null);
        _wakeEvent?.Dispose();
        _trayService?.Dispose();
        _themeService?.Dispose();
        _mutex?.Dispose();
        base.OnExit(e);
    }
}
