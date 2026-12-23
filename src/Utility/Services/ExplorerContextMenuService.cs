using Microsoft.Win32;
using Utility.Models;

namespace Utility.Services;

/// <summary>Registers / removes the user-scope (HKCU, no admin) "Utility" File Explorer context menu.</summary>
public static class ExplorerContextMenuService
{
    private const string FileMenuKey = @"Software\Classes\*\shell\UtilitySuite";
    private const string DirMenuKey = @"Software\Classes\Directory\shell\UtilityKompress";

    public static bool IsInstalled()
    {
        try
        {
            using var k = Registry.CurrentUser.OpenSubKey(FileMenuKey);
            return k is not null;
        }
        catch { return false; }
    }

    public static void SetEnabled(bool enabled, IReadOnlyCollection<string>? enabledApps = null)
    {
        try
        {
            if (!enabled)
            {
                Registry.CurrentUser.DeleteSubKeyTree(FileMenuKey, throwOnMissingSubKey: false);
                Registry.CurrentUser.DeleteSubKeyTree(DirMenuKey, throwOnMissingSubKey: false);
                return;
            }

            var exe = Environment.ProcessPath;
            if (string.IsNullOrWhiteSpace(exe)) return;

            var allowed = enabledApps is null
                ? new HashSet<string>(AppModuleCatalog.AllIds, StringComparer.OrdinalIgnoreCase)
                : new HashSet<string>(enabledApps, StringComparer.OrdinalIgnoreCase);

            using var root = Registry.CurrentUser.CreateSubKey(FileMenuKey);
            root.SetValue("MUIVerb", "Utility");
            root.SetValue("Icon", $"\"{exe}\",0");
            root.SetValue("SubCommands", "");

            // Clear stale subkeys so removed apps don't linger
            foreach (var sub in root.OpenSubKey("shell")?.GetSubKeyNames() ?? [])
                root.DeleteSubKeyTree($@"shell\{sub}", throwOnMissingSubKey: false);

            var items = new (string AppId, string Key, string Label, string Args)[]
            {
                ("",         "01_drop",     "Open in Utility (Drop Anything)", $"\"{exe}\" --drop \"%1\""),
                ("konvert",  "02_konvert",  "Convert with Konvert",            $"\"{exe}\" --open konvert \"%1\""),
                ("kompress", "03_kompress", "Compress with Kompress",          $"\"{exe}\" --open kompress \"%1\""),
                ("edit",     "04_edit",     "Edit with Edit",                  $"\"{exe}\" --open edit \"%1\""),
                ("bgdel",    "05_bgdel",    "Remove Background (BgDel)",       $"\"{exe}\" --open bgdel \"%1\""),
                ("extrak",   "06_extrak",   "Extract with Extrak",             $"\"{exe}\" --open extrak \"%1\""),
                ("kyuer",     "07_kyuer",     "QR Logo / Batch in Kyuer",         $"\"{exe}\" --open kyuer \"%1\""),
            };

            foreach (var (appId, key, label, args) in items)
            {
                if (!string.IsNullOrEmpty(appId) && !allowed.Contains(appId)) continue;
                using var itemKey = root.CreateSubKey($@"shell\{key}");
                itemKey.SetValue("", label);
                itemKey.SetValue("Icon", $"\"{exe}\",0");
                using var cmdKey = itemKey.CreateSubKey("command");
                cmdKey.SetValue("", args);
            }

            if (allowed.Contains("kompress"))
            {
                using var dirKey = Registry.CurrentUser.CreateSubKey(DirMenuKey);
                dirKey.SetValue("", "Compress Folder with Utility");
                dirKey.SetValue("Icon", $"\"{exe}\",0");
                using var dirCmd = dirKey.CreateSubKey("command");
                dirCmd.SetValue("", $"\"{exe}\" --open kompress \"%1\"");
            }
            else
            {
                Registry.CurrentUser.DeleteSubKeyTree(DirMenuKey, throwOnMissingSubKey: false);
            }
        }
        catch { }
    }
}
