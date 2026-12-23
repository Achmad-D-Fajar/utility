using System.Diagnostics;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using Utility.Models;
using Utility.Services;

namespace Utility.Views;

public partial class DesktopWidgetWindow : Window
{
    private readonly UtilityConfigService _configService;
    private readonly UtilityConfig _config;
    private readonly DesktopPinService _pinService;
    private readonly WidgetWorkspaceState _state;
    private readonly HashSet<string> _enabledApps;
    private DropInspectionResult? _activeDrop;
    private string _activeNav = "tools";
    private bool _wideMode = true;

    public WidgetWorkspaceState WorkspaceState => _state;

    public event Action<string, string?>? FeatureRequested;
    public event Action<string, string[], string?>? FilesDroppedOnFeature;
    public event Action<string, string, bool, string?>? UrlActionRequested;
    public event Action<string, string[]?>? PipelineRequested;
    public event Action? QuickLauncherRequested;
    public event Action? SettingsRequested;
    public event Action? ExitRequested;

    public DesktopWidgetWindow(UtilityConfigService configService, UtilityConfig config, HashSet<string>? enabledApps = null)
    {
        _configService = configService;
        _config = config;
        _enabledApps = enabledApps ?? new HashSet<string>(AppModuleCatalog.AllIds, StringComparer.OrdinalIgnoreCase);
        _pinService = new DesktopPinService(this);
        _state = configService.LoadWidgetState();
        InitializeComponent();

        Left = config.WidgetLeft;
        Top = config.WidgetTop;
        Width = Math.Max(240, config.WidgetWidth);
        Height = Math.Max(190, config.WidgetHeight);
        _pinService.ClampToVirtualScreen();

        PinToggle.IsChecked = config.WidgetPinToDesktop;
        LockToggle.IsChecked = config.WidgetLockPosition;
        UpdateLockVisual();
        ApplyResponsiveLayout(Width);
        UpdateNavLabels();
        RenderWorkspace();

        SourceInitialized += (_, _) => _pinService.Initialize(_config.WidgetPinToDesktop);
        LocationChanged += (_, _) => SaveBounds();
        SizeChanged += (_, _) => SaveBounds();
        Closing += (_, _) => _pinService.Dispose();
    }

    public void SnapToRightMiddleSlot()
    {
        var wa = System.Windows.Forms.Screen.PrimaryScreen?.WorkingArea ?? new System.Drawing.Rectangle(0, 0, 1920, 1080);
        // Fits right between Table & Task (0..460) and Inbox (780..1200) on 1920x1200, or cleanly centered right on other displays
        double w = Math.Min(426, wa.Width);
        double h = wa.Height >= 1100 ? 316 : Math.Max(220, wa.Height * 0.28);
        double top = wa.Height >= 1100 ? wa.Top + 462 : wa.Top + (wa.Height - h) / 2.0;
        Width = w;
        Height = h;
        Left = wa.Right - w;
        Top = top;
        _pinService.ClampToVirtualScreen();
        ApplyResponsiveLayout(w);
        SaveBounds();
    }

    private void ApplyResponsiveLayout(double width)
    {
        if (BodyGrid is null || ColLeft is null || ColRight is null || RowTop is null || RowBottom is null || DropZoneOuter is null || WorkspaceArea is null) return;
        bool wantWide = width >= 355;
        if (wantWide)
        {
            ColLeft.Width = new GridLength(1.08, GridUnitType.Star);
            ColRight.Width = new GridLength(1.0, GridUnitType.Star);
            RowTop.Height = new GridLength(1, GridUnitType.Star);
            RowBottom.Height = new GridLength(0);
            Grid.SetRow(DropZoneOuter, 0);
            Grid.SetColumn(DropZoneOuter, 0);
            Grid.SetColumnSpan(DropZoneOuter, 1);
            DropZoneOuter.Margin = new Thickness(0, 0, 3, 0);
            DropZoneOuter.MinHeight = 0;

            Grid.SetRow(WorkspaceArea, 0);
            Grid.SetColumn(WorkspaceArea, 1);
            Grid.SetColumnSpan(WorkspaceArea, 1);
        }
        else
        {
            ColLeft.Width = new GridLength(1, GridUnitType.Star);
            ColRight.Width = new GridLength(0);
            RowTop.Height = new GridLength(1, GridUnitType.Auto);
            RowBottom.Height = new GridLength(1, GridUnitType.Star);
            Grid.SetRow(DropZoneOuter, 0);
            Grid.SetColumn(DropZoneOuter, 0);
            Grid.SetColumnSpan(DropZoneOuter, 2);
            DropZoneOuter.Margin = new Thickness(0, 0, 0, 3);
            DropZoneOuter.MinHeight = Height < 290 ? 108 : 136;

            Grid.SetRow(WorkspaceArea, 1);
            Grid.SetColumn(WorkspaceArea, 0);
            Grid.SetColumnSpan(WorkspaceArea, 2);
        }
        _wideMode = wantWide;
    }

    public void InspectExternalFiles(string[] files)
    {
        if (files.Length == 0) return;
        Show();
        Activate();
        ShowDropResult(DropAnythingAnalyzer.AnalyzeFiles(files));
    }

    public void SyncStateFromConfig()
    {
        PinToggle.IsChecked = _config.WidgetPinToDesktop;
        LockToggle.IsChecked = _config.WidgetLockPosition;
        _pinService.ApplyPinMode(_config.WidgetPinToDesktop);
        UpdateLockVisual();
    }

    public void RecordRecentFile(string filePath, string toolName)
    {
        if (string.IsNullOrWhiteSpace(filePath) || !File.Exists(filePath)) return;
        Dispatcher.BeginInvoke(() =>
        {
            try
            {
                var fi = new FileInfo(filePath);
                _state.RecentFiles.RemoveAll(f => string.Equals(f.FilePath, fi.FullName, StringComparison.OrdinalIgnoreCase));
                _state.RecentFiles.Insert(0, new RecentFileEntry
                {
                    FilePath = fi.FullName,
                    FileName = fi.Name,
                    ExtLabel = string.IsNullOrEmpty(fi.Extension) ? "FILE" : fi.Extension.TrimStart('.').ToUpperInvariant(),
                    SizeBytes = fi.Length,
                    LastTool = toolName,
                    LastUsedUtc = DateTime.UtcNow
                });
                if (_state.RecentFiles.Count > 24) _state.RecentFiles.RemoveRange(24, _state.RecentFiles.Count - 24);
                _configService.SaveWidgetState(_state);
                UpdateNavLabels();
                if (_activeNav == "recent") RenderWorkspace();
            }
            catch { }
        });
    }

    public void RecordRecentTool(string featureId)
    {
        if (string.IsNullOrWhiteSpace(featureId)) return;
        var existing = _state.RecentTools.FirstOrDefault(r => string.Equals(r.FeatureId, featureId, StringComparison.OrdinalIgnoreCase));
        if (existing is not null)
        {
            existing.LastUsedUtc = DateTime.UtcNow;
            existing.OpenCount++;
            _state.RecentTools.Remove(existing);
            _state.RecentTools.Insert(0, existing);
        }
        else
        {
            _state.RecentTools.Insert(0, new RecentToolEntry
            {
                FeatureId = featureId,
                LastUsedUtc = DateTime.UtcNow,
                OpenCount = 1
            });
        }
        if (_state.RecentTools.Count > 20) _state.RecentTools.RemoveRange(20, _state.RecentTools.Count - 20);
        _configService.SaveWidgetState(_state);
        UpdateNavLabels();
        RenderWorkspace();
    }

    private void TogglePinFeature(string featureId)
    {
        if (_state.PinnedFeatureIds.Any(id => string.Equals(id, featureId, StringComparison.OrdinalIgnoreCase)))
            _state.PinnedFeatureIds.RemoveAll(id => string.Equals(id, featureId, StringComparison.OrdinalIgnoreCase));
        else
            _state.PinnedFeatureIds.Add(featureId);

        _configService.SaveWidgetState(_state);
        UpdateNavLabels();
        RenderWorkspace();
    }

    private bool IsFeaturePinned(string featureId) =>
        _state.PinnedFeatureIds.Any(id => string.Equals(id, featureId, StringComparison.OrdinalIgnoreCase));

    private void UpdateNavLabels()
    {
        if (NavPinned is null || NavRecent is null) return;
        NavPinned.Content = _state.PinnedFeatureIds.Count > 0 ? $"Pin({_state.PinnedFeatureIds.Count})" : "Pin";
        var recCount = _state.RecentFiles.Count + _state.RecentTools.Count;
        NavRecent.Content = recCount > 0 ? $"Rec({recCount})" : "Rec";
    }

    private void ShowDropResult(DropInspectionResult result)
    {
        _activeDrop = result;
        DropIdlePanel.Visibility = Visibility.Collapsed;
        DropDetectedPanel.Visibility = Visibility.Visible;
        DropHintText.Visibility = Visibility.Collapsed;

        DetectedBadgeText.Text = result.BadgeText;
        DetectedNameText.Text = result.PrimaryName;
        DetectedMetaText.Text = result.MetaText;

        if (!string.IsNullOrEmpty(result.PreviewImagePath) && File.Exists(result.PreviewImagePath))
        {
            try
            {
                var bmp = new BitmapImage();
                bmp.BeginInit();
                bmp.DecodePixelWidth = 96;
                bmp.CacheOption = BitmapCacheOption.OnLoad;
                bmp.UriSource = new Uri(result.PreviewImagePath);
                bmp.EndInit();
                bmp.Freeze();
                DetectedThumbImage.Source = bmp;
                DetectedThumbBorder.Visibility = Visibility.Visible;
            }
            catch { DetectedThumbBorder.Visibility = Visibility.Collapsed; }
        }
        else
        {
            DetectedThumbBorder.Visibility = Visibility.Collapsed;
        }

        SuggestionsHost.Children.Clear();
        foreach (var s in result.Suggestions.Where(s => _enabledApps.Contains(s.Tab)))
            SuggestionsHost.Children.Add(BuildSuggestionButton(s));
    }

    private System.Windows.Controls.Button BuildSuggestionButton(DropActionSuggestion s)
    {
        var row = new DockPanel();
        var rightTxt = new TextBlock
        {
            Text = s.IsPrimary ? "↵" : "→",
            FontFamily = ResFont("MonoFontFamily"),
            FontSize = 9.5,
            VerticalAlignment = VerticalAlignment.Center,
            Margin = new Thickness(4, 0, 0, 0)
        };
        DockPanel.SetDock(rightTxt, Dock.Right);
        row.Children.Add(rightTxt);

        var icon = new System.Windows.Controls.Image
        {
            Source = new BitmapImage(new Uri(s.IconUri)),
            Width = 13,
            Height = 13,
            Margin = new Thickness(0, 0, 5, 0),
            VerticalAlignment = VerticalAlignment.Center
        };
        RenderOptions.SetBitmapScalingMode(icon, BitmapScalingMode.NearestNeighbor);
        DockPanel.SetDock(icon, Dock.Left);
        row.Children.Add(icon);

        var textStack = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
        textStack.Children.Add(new TextBlock
        {
            Text = s.Title,
            FontSize = 10.5,
            FontWeight = s.IsPrimary ? FontWeights.SemiBold : FontWeights.Normal,
            TextTrimming = TextTrimming.CharacterEllipsis
        });
        textStack.Children.Add(new TextBlock
        {
            Text = s.ToolLabel,
            FontSize = 8.5,
            Opacity = s.IsPrimary ? 0.85 : 0.72
        });
        row.Children.Add(textStack);

        var btn = new System.Windows.Controls.Button
        {
            Style = s.IsPrimary ? (Style)FindResource("RetroPrimaryButton") : (Style)FindResource("WidgetFeatureButton"),
            Content = row,
            HorizontalContentAlignment = System.Windows.HorizontalAlignment.Stretch,
            Margin = new Thickness(0, 0, 0, 2),
            Padding = new Thickness(5, 2, 5, 2),
            MinHeight = 22
        };
        btn.Click += (_, _) => ExecuteSuggestion(s);
        return btn;
    }

    private void ExecuteSuggestion(DropActionSuggestion s)
    {
        if (_activeDrop is null) return;
        var drop = _activeDrop;

        if (drop.IsUrl)
        {
            if (string.Equals(s.Tab, "kyuer", StringComparison.OrdinalIgnoreCase))
            {
                UrlActionRequested?.Invoke(drop.Url, "kyuer", false, null);
                RecordRecentTool("kyuer:url");
            }
            else
            {
                var mode = s.Arg is "audio" or "post" or "transcript" ? s.Arg : "video";
                UrlActionRequested?.Invoke(drop.Url, mode, s.AutoStart, s.Quality);
                RecordRecentTool(s.Arg == "lowres" ? "grappost:lowres" : s.Arg == "transcript" ? "grappost:transcript" : "grappost:single");
            }
        }
        else if (drop.Files.Length > 0)
        {
            FilesDroppedOnFeature?.Invoke(s.Tab, drop.Files, s.Arg);
            foreach (var f in drop.Files.Take(4))
                RecordRecentFile(f, s.ToolLabel);
            var def = WidgetFeatureCatalog.FindByTabArg(s.Tab, s.Arg);
            if (def is not null) RecordRecentTool(def.Id);
        }
        ClearDrop();
    }

    private void ClearDrop()
    {
        _activeDrop = null;
        DropDetectedPanel.Visibility = Visibility.Collapsed;
        DropIdlePanel.Visibility = Visibility.Visible;
        SuggestionsHost.Children.Clear();
    }

    private void RenderWorkspace()
    {
        if (WorkspaceHost is null) return;
        WorkspaceHost.Children.Clear();

        if (_activeNav == "pinned") { RenderPinnedView(); return; }
        if (_activeNav == "recent") { RenderRecentView(); return; }
        if (_activeNav == "flows") { RenderFlowsView(); return; }
        RenderToolsView();
    }

    private void RenderFlowsView()
    {
        var flows = PipelineCatalog.All.Where(pl => AppModuleCatalog.IsPipelineAllowed(pl.Id, _enabledApps)).ToList();
        var card = CreateSectionCard("1-Click Pipelines", null);
        if (flows.Count == 0)
        {
            card.ChildPanel.Children.Add(new TextBlock { Text = "Enable paired apps to unlock 1-click pipelines.", FontSize = 9.5, Foreground = ResBrush("InkMutedBrush"), Margin = new Thickness(4), TextWrapping = TextWrapping.Wrap });
        }
        foreach (var pl in flows)
        {
            var content = new StackPanel { Orientation = System.Windows.Controls.Orientation.Horizontal };
            var ic = new System.Windows.Controls.Image { Source = new BitmapImage(new Uri(pl.IconUri)), Width = 14, Height = 14, Margin = new Thickness(0, 0, 6, 0), VerticalAlignment = VerticalAlignment.Center };
            RenderOptions.SetBitmapScalingMode(ic, BitmapScalingMode.NearestNeighbor);
            content.Children.Add(ic);
            var stack = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            stack.Children.Add(new TextBlock { Text = pl.Title, FontSize = 10.5, FontWeight = FontWeights.SemiBold, TextTrimming = TextTrimming.CharacterEllipsis });
            stack.Children.Add(new TextBlock { Text = pl.Subtitle, FontSize = 8.5, Foreground = ResBrush("InkMutedBrush"), TextTrimming = TextTrimming.CharacterEllipsis });
            content.Children.Add(stack);

            var btn = new System.Windows.Controls.Button
            {
                Style = (Style)FindResource("WidgetFeatureButton"),
                Content = content,
                Padding = new Thickness(4, 3, 4, 3)
            };
            var captured = pl.Id;
            btn.Click += (_, _) => PipelineRequested?.Invoke(captured, null);
            card.ChildPanel.Children.Add(btn);
        }
        WorkspaceHost.Children.Add(card.Border);
    }

    private void RenderToolsView()
    {
        var pinnedDefs = _state.PinnedFeatureIds
            .Select(WidgetFeatureCatalog.Find)
            .Where(d => d is not null && _enabledApps.Contains(d.Tab))
            .Cast<WidgetFeatureDef>()
            .ToList();
        if (pinnedDefs.Count > 0)
        {
            var pinBox = CreateSectionCard("★ Pinned", null);
            foreach (var def in pinnedDefs)
                pinBox.ChildPanel.Children.Add(BuildFeatureRow(def, compact: true));
            WorkspaceHost.Children.Add(pinBox.Border);
        }

        var groups = new (string Id, string Name, string Icon)[]
        {
            ("konvert",  "Konvert",  WidgetFeatureCatalog.KonvertIcon),
            ("grappost", "Grappost", WidgetFeatureCatalog.GrappostIcon),
            ("bgdel",    "BgDel",    WidgetFeatureCatalog.BgDelIcon),
            ("kompress", "Kompress", WidgetFeatureCatalog.KompressIcon),
            ("edid",     "Edid",     WidgetFeatureCatalog.EdidIcon),
            ("extrak",   "Extrak",   WidgetFeatureCatalog.ExtrakIcon),
            ("kyuer",     "Kyuer",     WidgetFeatureCatalog.KyuerIcon)
        };

        foreach (var g in groups.Where(g => _enabledApps.Contains(g.Id)))
        {
            var card = CreateSectionCard(g.Name, g.Icon);
            foreach (var def in WidgetFeatureCatalog.All.Where(f => f.Group == g.Name))
                card.ChildPanel.Children.Add(BuildFeatureRow(def, compact: _wideMode));
            WorkspaceHost.Children.Add(card.Border);
        }
    }

    private void RenderPinnedView()
    {
        var pinnedDefs = _state.PinnedFeatureIds
            .Select(WidgetFeatureCatalog.Find)
            .Where(d => d is not null && _enabledApps.Contains(d.Tab))
            .Cast<WidgetFeatureDef>()
            .ToList();

        if (pinnedDefs.Count == 0)
        {
            WorkspaceHost.Children.Add(new Border
            {
                Margin = new Thickness(2, 4, 2, 2),
                Padding = new Thickness(10, 12, 10, 12),
                Background = ResBrush("SurfaceAltBrush"),
                BorderBrush = ResBrush("RuleBrush"),
                BorderThickness = new Thickness(1),
                Child = new StackPanel
                {
                    Children =
                    {
                        new TextBlock { Text = "☆ Pin favorites", FontSize = 11.5, FontWeight = FontWeights.SemiBold, HorizontalAlignment = System.Windows.HorizontalAlignment.Center },
                        new TextBlock { Text = "Click ☆ on any tool to pin it here.", FontSize = 9.5, TextWrapping = TextWrapping.Wrap, TextAlignment = TextAlignment.Center, Margin = new Thickness(0, 3, 0, 0), Foreground = ResBrush("InkMutedBrush") }
                    }
                }
            });
            return;
        }

        var card = CreateSectionCard($"Pinned ({pinnedDefs.Count})", null);
        foreach (var def in pinnedDefs)
            card.ChildPanel.Children.Add(BuildFeatureRow(def, compact: false, showSubtitle: true));
        WorkspaceHost.Children.Add(card.Border);
    }

    private void RenderRecentView()
    {
        var topBar = new DockPanel { Margin = new Thickness(2, 0, 2, 4) };
        var clearBtn = new System.Windows.Controls.Button
        {
            Style = (Style)FindResource("RetroRowActionButton"),
            Content = "Clear",
            FontSize = 9,
            MinHeight = 17,
            Padding = new Thickness(5, 0, 5, 0)
        };
        clearBtn.Click += (_, _) =>
        {
            _state.RecentFiles.Clear();
            _state.RecentTools.Clear();
            _configService.SaveWidgetState(_state);
            UpdateNavLabels();
            RenderWorkspace();
        };
        DockPanel.SetDock(clearBtn, Dock.Right);
        topBar.Children.Add(clearBtn);
        topBar.Children.Add(new TextBlock { Text = "Recent", FontSize = 10, VerticalAlignment = VerticalAlignment.Center, Foreground = ResBrush("InkMutedBrush") });
        WorkspaceHost.Children.Add(topBar);

        if (_state.RecentFiles.Count == 0 && _state.RecentTools.Count == 0)
        {
            WorkspaceHost.Children.Add(new Border
            {
                Padding = new Thickness(8, 12, 8, 12),
                Background = ResBrush("SurfaceAltBrush"),
                BorderBrush = ResBrush("RuleBrush"),
                BorderThickness = new Thickness(1),
                Child = new TextBlock { Text = "Nothing here yet.", FontSize = 10, HorizontalAlignment = System.Windows.HorizontalAlignment.Center, Foreground = ResBrush("InkMutedBrush") }
            });
            return;
        }

        if (_state.RecentFiles.Count > 0)
        {
            var fc = CreateSectionCard($"Files ({_state.RecentFiles.Count})", null);
            foreach (var rf in _state.RecentFiles.Take(10))
                fc.ChildPanel.Children.Add(BuildRecentFileRow(rf));
            WorkspaceHost.Children.Add(fc.Border);
        }

        if (_state.RecentTools.Count > 0)
        {
            var tc = CreateSectionCard($"Tools ({_state.RecentTools.Count})", null);
            foreach (var rt in _state.RecentTools.Take(10))
            {
                var def = WidgetFeatureCatalog.Find(rt.FeatureId);
                if (def is null || !_enabledApps.Contains(def.Tab)) continue;
                var row = new DockPanel { Margin = new Thickness(1, 0, 1, 1) };
                var meta = new TextBlock
                {
                    Text = DropAnythingAnalyzer.RelativeTime(rt.LastUsedUtc),
                    FontFamily = ResFont("MonoFontFamily"),
                    FontSize = 8.5,
                    VerticalAlignment = VerticalAlignment.Center,
                    Margin = new Thickness(3, 0, 2, 0),
                    Foreground = ResBrush("InkMutedBrush")
                };
                DockPanel.SetDock(meta, Dock.Right);
                row.Children.Add(meta);
                var btn = new System.Windows.Controls.Button
                {
                    Style = (Style)FindResource("WidgetFeatureButton"),
                    Content = new TextBlock { Text = def.Title, FontSize = 10, TextTrimming = TextTrimming.CharacterEllipsis },
                    Padding = new Thickness(4, 2, 3, 2)
                };
                btn.Click += (_, _) => LaunchFeature(def);
                row.Children.Add(btn);
                tc.ChildPanel.Children.Add(row);
            }
            WorkspaceHost.Children.Add(tc.Border);
        }
    }

    private (Border Border, StackPanel ChildPanel) CreateSectionCard(string title, string? iconUri)
    {
        var inner = new StackPanel();
        var header = new StackPanel { Orientation = System.Windows.Controls.Orientation.Horizontal, Margin = new Thickness(3, 1, 3, 2) };
        if (!string.IsNullOrEmpty(iconUri))
        {
            var ic = new System.Windows.Controls.Image { Source = new BitmapImage(new Uri(iconUri)), Width = 13, Height = 13, Margin = new Thickness(0, 0, 5, 0) };
            RenderOptions.SetBitmapScalingMode(ic, BitmapScalingMode.NearestNeighbor);
            header.Children.Add(ic);
        }
        header.Children.Add(new TextBlock { Text = title, FontWeight = FontWeights.SemiBold, FontSize = 10.5, VerticalAlignment = VerticalAlignment.Center, Foreground = ResBrush("InkPrimaryBrush") });
        inner.Children.Add(header);

        var border = new Border
        {
            Margin = new Thickness(0, 0, 0, 4),
            Padding = new Thickness(2),
            Background = ResBrush("SurfaceAltBrush"),
            BorderBrush = ResBrush("RuleBrush"),
            BorderThickness = new Thickness(1),
            Child = inner
        };
        return (border, inner);
    }

    private UIElement BuildFeatureRow(WidgetFeatureDef def, bool compact, bool showSubtitle = false)
    {
        var row = new DockPanel();
        var pinned = IsFeaturePinned(def.Id);
        var starBtn = new System.Windows.Controls.Button
        {
            Style = (Style)FindResource("WidgetFeatureButton"),
            Content = new TextBlock { Text = pinned ? "★" : "☆", FontSize = 10, Foreground = pinned ? ResBrush("AccentBrush") : ResBrush("InkMutedBrush") },
            Width = 18,
            Padding = new Thickness(0),
            HorizontalContentAlignment = System.Windows.HorizontalAlignment.Center,
            ToolTip = pinned ? "Unpin" : "Pin"
        };
        starBtn.Click += (_, e) => { e.Handled = true; TogglePinFeature(def.Id); };
        DockPanel.SetDock(starBtn, Dock.Right);
        row.Children.Add(starBtn);

        var labelStack = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
        labelStack.Children.Add(new TextBlock { Text = def.Title, FontSize = compact ? 10 : 10.5, TextTrimming = TextTrimming.CharacterEllipsis });
        if (showSubtitle && !string.IsNullOrEmpty(def.Subtitle))
            labelStack.Children.Add(new TextBlock { Text = $"{def.Group} · {def.Subtitle}", FontSize = 8.5, Foreground = ResBrush("InkMutedBrush"), TextTrimming = TextTrimming.CharacterEllipsis });

        var mainBtn = new System.Windows.Controls.Button
        {
            Style = (Style)FindResource("WidgetFeatureButton"),
            Content = labelStack,
            Padding = new Thickness(4, compact ? 1 : 2, 2, compact ? 1 : 2)
        };
        mainBtn.Click += (_, _) => LaunchFeature(def);
        row.Children.Add(mainBtn);
        return row;
    }

    private UIElement BuildRecentFileRow(RecentFileEntry rf)
    {
        var row = new DockPanel { Margin = new Thickness(1, 0, 1, 1) };
        var rmBtn = new System.Windows.Controls.Button
        {
            Style = (Style)FindResource("WidgetFeatureButton"),
            Content = new TextBlock { Text = "×", FontSize = 10, Foreground = ResBrush("InkMutedBrush") },
            Width = 16,
            Padding = new Thickness(0),
            HorizontalContentAlignment = System.Windows.HorizontalAlignment.Center
        };
        rmBtn.Click += (_, _) => { _state.RecentFiles.Remove(rf); _configService.SaveWidgetState(_state); UpdateNavLabels(); RenderWorkspace(); };
        DockPanel.SetDock(rmBtn, Dock.Right);
        row.Children.Add(rmBtn);

        var stack = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
        stack.Children.Add(new TextBlock { Text = rf.FileName, FontSize = 10, FontWeight = FontWeights.SemiBold, TextTrimming = TextTrimming.CharacterEllipsis });
        stack.Children.Add(new TextBlock { Text = $"{rf.ExtLabel} · {DropAnythingAnalyzer.RelativeTime(rf.LastUsedUtc)} → {rf.LastTool}", FontSize = 8, Foreground = ResBrush("InkMutedBrush"), TextTrimming = TextTrimming.CharacterEllipsis });

        var btn = new System.Windows.Controls.Button
        {
            Style = (Style)FindResource("WidgetFeatureButton"),
            Content = stack,
            Padding = new Thickness(3, 1, 2, 1),
            ToolTip = "Click to inspect in Drop anything"
        };
        btn.Click += (_, _) => { if (File.Exists(rf.FilePath)) ShowDropResult(DropAnythingAnalyzer.AnalyzeFiles([rf.FilePath])); else ShowDropHint("File was moved or deleted."); };
        row.Children.Add(btn);
        return row;
    }

    private void LaunchFeature(WidgetFeatureDef def)
    {
        RecordRecentTool(def.Id);
        FeatureRequested?.Invoke(def.Tab, def.Arg);
    }

    private void ShowDropHint(string msg)
    {
        DropHintText.Text = msg;
        DropHintText.Visibility = Visibility.Visible;
    }

    private void HandlePaste()
    {
        try
        {
            if (System.Windows.Clipboard.ContainsFileDropList())
            {
                var files = System.Windows.Clipboard.GetFileDropList().Cast<string>().Where(File.Exists).ToArray();
                if (files.Length > 0) { ShowDropResult(DropAnythingAnalyzer.AnalyzeFiles(files)); return; }
            }
            if (System.Windows.Clipboard.ContainsImage())
            {
                var img = System.Windows.Clipboard.GetImage();
                if (img is not null)
                {
                    var dir = Path.Combine(_configService.AppDataDir, "clipboard");
                    Directory.CreateDirectory(dir);
                    var path = Path.Combine(dir, $"clip_{DateTime.Now:yyyyMMdd_HHmmss}.png");
                    using (var fs = new FileStream(path, FileMode.Create))
                    {
                        var enc = new PngBitmapEncoder();
                        enc.Frames.Add(BitmapFrame.Create(img));
                        enc.Save(fs);
                    }
                    ShowDropResult(DropAnythingAnalyzer.AnalyzeFiles([path]));
                    return;
                }
            }
            if (System.Windows.Clipboard.ContainsText())
            {
                var txt = System.Windows.Clipboard.GetText().Trim();
                if (Uri.TryCreate(txt, UriKind.Absolute, out var uri) && (uri.Scheme == "http" || uri.Scheme == "https"))
                { ShowDropResult(DropAnythingAnalyzer.AnalyzeUrl(txt)); return; }
                if (File.Exists(txt))
                { ShowDropResult(DropAnythingAnalyzer.AnalyzeFiles([txt])); return; }
                ShowDropHint("Copy a file, screenshot, or URL, then press Ctrl+V.");
                return;
            }
            ShowDropHint("Clipboard is empty.");
        }
        catch (Exception ex) { ShowDropHint(ex.Message); }
    }

    private System.Windows.Media.Brush ResBrush(string key) => (System.Windows.Media.Brush)FindResource(key);
    private System.Windows.Media.FontFamily ResFont(string key) => (System.Windows.Media.FontFamily)FindResource(key);

    private void SaveBounds()
    {
        if (!IsLoaded) return;
        _config.WidgetLeft = Left;
        _config.WidgetTop = Top;
        _config.WidgetWidth = ActualWidth;
        _config.WidgetHeight = ActualHeight;
        _configService.Save(_config);
    }

    private void UpdateLockVisual()
    {
        var locked = _config.WidgetLockPosition;
        var key = locked ? "IconLockGeo" : "IconUnlockGeo";
        if (System.Windows.Application.Current?.TryFindResource(key) is Geometry geo)
            LockIconPath.Data = geo;
        LockToggle.ToolTip = locked ? "Unlock position and size" : "Lock position and size";
        ResizeMode = locked ? ResizeMode.NoResize : ResizeMode.CanResizeWithGrip;
        if (System.Windows.Shell.WindowChrome.GetWindowChrome(this) is { } chrome)
            chrome.ResizeBorderThickness = locked ? new Thickness(0) : new Thickness(5);
        if (TitleBarBorder is not null)
            TitleBarBorder.Cursor = locked ? System.Windows.Input.Cursors.Arrow : System.Windows.Input.Cursors.SizeAll;
    }

    private void TitleBar_MouseLeftButtonDown(object sender, MouseButtonEventArgs e)
    {
        if (!_config.WidgetLockPosition && e.ButtonState == MouseButtonState.Pressed)
            DragMove();
    }

    private void Widget_SizeChanged(object sender, SizeChangedEventArgs e) => ApplyResponsiveLayout(e.NewSize.Width);
    private void QuickLauncher_Click(object sender, RoutedEventArgs e) => QuickLauncherRequested?.Invoke();
    private void SnapRightSlot_Click(object sender, RoutedEventArgs e) => SnapToRightMiddleSlot();
    private void PinToggle_Click(object sender, RoutedEventArgs e) { _config.WidgetPinToDesktop = PinToggle.IsChecked == true; _pinService.ApplyPinMode(_config.WidgetPinToDesktop); _configService.Save(_config); }
    private void LockToggle_Click(object sender, RoutedEventArgs e) { _config.WidgetLockPosition = LockToggle.IsChecked == true; UpdateLockVisual(); _configService.Save(_config); }
    private void Settings_Click(object sender, RoutedEventArgs e) => SettingsRequested?.Invoke();
    private void Hide_Click(object sender, RoutedEventArgs e) => Hide();
    private void Exit_Click(object sender, RoutedEventArgs e) => ExitRequested?.Invoke();
    private void OpenMain_Click(object sender, RoutedEventArgs e) => FeatureRequested?.Invoke(_config.LastTab, null);
    private void ClearDrop_Click(object sender, RoutedEventArgs e) => ClearDrop();
    private void PasteClipboard_Click(object sender, RoutedEventArgs e) => HandlePaste();

    private void ChooseFile_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new Microsoft.Win32.OpenFileDialog { Multiselect = true, Title = "Drop anything into Utility" };
        if (dlg.ShowDialog() == true && dlg.FileNames.Length > 0)
            ShowDropResult(DropAnythingAnalyzer.AnalyzeFiles(dlg.FileNames));
    }

    private void WidgetNav_Checked(object sender, RoutedEventArgs e)
    {
        if (!IsLoaded || WorkspaceHost is null) return;
        if (sender == NavPinned) _activeNav = "pinned";
        else if (sender == NavRecent) _activeNav = "recent";
        else if (sender == NavFlows) _activeNav = "flows";
        else _activeNav = "tools";
        RenderWorkspace();
    }

    private void Widget_PreviewKeyDown(object sender, System.Windows.Input.KeyEventArgs e)
    {
        if (e.Key == Key.K && (Keyboard.Modifiers & ModifierKeys.Control) == ModifierKeys.Control)
        {
            e.Handled = true;
            QuickLauncherRequested?.Invoke();
        }
        else if (e.Key == Key.V && (Keyboard.Modifiers & ModifierKeys.Control) == ModifierKeys.Control)
        {
            e.Handled = true;
            HandlePaste();
        }
        else if (e.Key == Key.Enter && _activeDrop is not null && _activeDrop.Suggestions.Count > 0)
        {
            e.Handled = true;
            ExecuteSuggestion(_activeDrop.Suggestions[0]);
        }
        else if (e.Key == Key.Escape && _activeDrop is not null)
        {
            e.Handled = true;
            ClearDrop();
        }
    }

    private void Widget_DragOver(object sender, System.Windows.DragEventArgs e)
    {
        var ok = e.Data.GetDataPresent(System.Windows.DataFormats.FileDrop) || e.Data.GetDataPresent(System.Windows.DataFormats.UnicodeText);
        e.Effects = ok ? System.Windows.DragDropEffects.Copy : System.Windows.DragDropEffects.None;
        if (ok) { DropZoneOuter.Background = ResBrush("SelectionBrush"); DropZoneDash.Stroke = ResBrush("AccentBrush"); }
        e.Handled = true;
    }

    private void Widget_DragLeave(object sender, System.Windows.DragEventArgs e)
    {
        DropZoneOuter.Background = ResBrush("SurfaceBrush");
        DropZoneDash.Stroke = ResBrush("BevelDarkBrush");
    }

    private void Widget_Drop(object sender, System.Windows.DragEventArgs e)
    {
        DropZoneOuter.Background = ResBrush("SurfaceBrush");
        DropZoneDash.Stroke = ResBrush("BevelDarkBrush");

        if (e.Data.GetData(System.Windows.DataFormats.FileDrop) is string[] files && files.Length > 0)
        { ShowDropResult(DropAnythingAnalyzer.AnalyzeFiles(files)); Activate(); return; }
        if (e.Data.GetData(System.Windows.DataFormats.UnicodeText) is string text)
        {
            var trimmed = text.Trim();
            if (Uri.TryCreate(trimmed, UriKind.Absolute, out var uri) && (uri.Scheme == "http" || uri.Scheme == "https"))
            { ShowDropResult(DropAnythingAnalyzer.AnalyzeUrl(trimmed)); Activate(); }
        }
    }
}
