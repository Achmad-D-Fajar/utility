using System.Windows;
using System.Windows.Input;
using Utility.Models;

namespace Utility.Views;

public sealed class QuickLauncherItem
{
    public string Kind { get; init; } = "tool"; // "tool", "pipeline", "file"
    public string Id { get; init; } = "";
    public string Tab { get; init; } = "";
    public string? Arg { get; init; }
    public string FilePath { get; init; } = "";
    public string Title { get; init; } = "";
    public string Subtitle { get; init; } = "";
    public string Badge { get; init; } = "";
    public string IconUri { get; init; } = "pack://application:,,,/Assets/utility.ico";
}

public partial class QuickLauncherWindow : Window
{
    private readonly List<QuickLauncherItem> _allItems = [];
    public QuickLauncherItem? SelectedAction { get; private set; }

    public QuickLauncherWindow(WidgetWorkspaceState state, HashSet<string>? enabledApps = null)
    {
        InitializeComponent();
        var allowed = enabledApps ?? new HashSet<string>(AppModuleCatalog.AllIds, StringComparer.OrdinalIgnoreCase);

        var addedToolIds = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        // 1. Pinned Tools
        foreach (var id in state.PinnedFeatureIds)
        {
            var def = WidgetFeatureCatalog.Find(id);
            if (def is not null && allowed.Contains(def.Tab) && addedToolIds.Add(def.Id))
                _allItems.Add(new QuickLauncherItem { Kind = "tool", Id = def.Id, Tab = def.Tab, Arg = def.Arg, Title = def.Title, Subtitle = $"{def.Group} · {def.Subtitle}", Badge = "PINNED", IconUri = def.IconUri });
        }

        // 2. Recent Tools
        foreach (var rt in state.RecentTools.Take(8))
        {
            var def = WidgetFeatureCatalog.Find(rt.FeatureId);
            if (def is not null && allowed.Contains(def.Tab) && addedToolIds.Add(def.Id))
                _allItems.Add(new QuickLauncherItem { Kind = "tool", Id = def.Id, Tab = def.Tab, Arg = def.Arg, Title = def.Title, Subtitle = $"{def.Group} · {DropAnythingAnalyzer.RelativeTime(rt.LastUsedUtc)}", Badge = "RECENT", IconUri = def.IconUri });
        }

        // 3. Recent Files
        foreach (var rf in state.RecentFiles.Take(10))
        {
            _allItems.Add(new QuickLauncherItem
            {
                Kind = "file",
                FilePath = rf.FilePath,
                Title = rf.FileName,
                Subtitle = $"{rf.ExtLabel} · {DropAnythingAnalyzer.FormatBytes(rf.SizeBytes)} · → {rf.LastTool}",
                Badge = "FILE",
                IconUri = "pack://application:,,,/Assets/utility.ico"
            });
        }

        // 4. 1-Click Pipelines
        foreach (var pl in PipelineCatalog.All.Where(p => AppModuleCatalog.IsPipelineAllowed(p.Id, allowed)))
            _allItems.Add(new QuickLauncherItem { Kind = "pipeline", Id = pl.Id, Title = pl.Title, Subtitle = pl.Subtitle, Badge = "FLOW", IconUri = pl.IconUri });

        // 5. Remaining Tools
        foreach (var def in WidgetFeatureCatalog.All.Where(d => allowed.Contains(d.Tab)))
            if (addedToolIds.Add(def.Id))
                _allItems.Add(new QuickLauncherItem { Kind = "tool", Id = def.Id, Tab = def.Tab, Arg = def.Arg, Title = def.Title, Subtitle = $"{def.Group} · {def.Subtitle}", Badge = def.Group.ToUpperInvariant(), IconUri = def.IconUri });

        ApplyFilter("");
        Loaded += (_, _) => SearchBox.Focus();
    }

    private void ApplyFilter(string query)
    {
        var q = (query ?? "").Trim();
        var filtered = string.IsNullOrEmpty(q)
            ? _allItems
            : _allItems.Where(i =>
                i.Title.Contains(q, StringComparison.OrdinalIgnoreCase) ||
                i.Subtitle.Contains(q, StringComparison.OrdinalIgnoreCase) ||
                i.Badge.Contains(q, StringComparison.OrdinalIgnoreCase)).ToList();
        ResultsList.ItemsSource = filtered;
        if (filtered.Count > 0) ResultsList.SelectedIndex = 0;
    }

    private void ConfirmSelection()
    {
        if (ResultsList.SelectedItem is QuickLauncherItem item)
        {
            SelectedAction = item;
            DialogResult = true;
            Close();
        }
    }

    private void Search_Changed(object sender, System.Windows.Controls.TextChangedEventArgs e) => ApplyFilter(SearchBox.Text);
    private void Results_DoubleClick(object sender, MouseButtonEventArgs e) => ConfirmSelection();
    private void Close_Click(object sender, RoutedEventArgs e) => Close();

    private void Window_PreviewKeyDown(object sender, System.Windows.Input.KeyEventArgs e)
    {
        if (e.Key == Key.Escape)
        {
            e.Handled = true;
            Close();
        }
        else if (e.Key == Key.Enter)
        {
            e.Handled = true;
            ConfirmSelection();
        }
        else if (e.Key == Key.Down && ResultsList.Items.Count > 0)
        {
            e.Handled = true;
            ResultsList.SelectedIndex = Math.Min(ResultsList.Items.Count - 1, ResultsList.SelectedIndex + 1);
            ResultsList.ScrollIntoView(ResultsList.SelectedItem);
        }
        else if (e.Key == Key.Up && ResultsList.Items.Count > 0)
        {
            e.Handled = true;
            ResultsList.SelectedIndex = Math.Max(0, ResultsList.SelectedIndex - 1);
            ResultsList.ScrollIntoView(ResultsList.SelectedItem);
        }
    }
}
