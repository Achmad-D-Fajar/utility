using System.Collections.ObjectModel;
using System.ComponentModel;
using System.Runtime.CompilerServices;
using System.Windows;

namespace Utility.Models;

public sealed class TargetOption
{
    public string Ext { get; set; } = "";
    public string Label { get; set; } = "";
    public string Route { get; set; } = "";
    public int Hops { get; set; } = 1;
    public override string ToString() => Hops > 1 ? $"{Label} ({Hops} steps)" : Label;
}

public sealed class KonvertItem : INotifyPropertyChanged
{
    private string _targetExt = "";
    private string _qualityOption = "balanced";
    private string _status = "Ready";
    private double _progress;
    private string _stageText = "";
    private string _routeText = "";
    private string _outputPath = "";
    private string _errorMessage = "";
    private bool _isRunning;
    private bool _isDone;
    private bool _hasError;

    public string FilePath { get; init; } = "";
    public string FileName { get; init; } = "";
    public string SrcExt { get; init; } = "";
    public string SrcExtUpper => SrcExt.ToUpperInvariant();
    public long SizeBytes { get; init; }
    public string SizeText { get; init; } = "";
    public ObservableCollection<TargetOption> AvailableTargets { get; } = [];
    public ObservableCollection<string> QualityChoices { get; } = ["balanced", "high", "compact", "lossless"];
    public CancellationTokenSource? CancelSource { get; set; }

    public string TargetExt
    {
        get => _targetExt;
        set
        {
            if (_targetExt == value) return;
            _targetExt = value;
            OnPropertyChanged();
            var match = AvailableTargets.FirstOrDefault(t => t.Ext == _targetExt);
            if (match is not null) RouteText = match.Route;
            UpdateQualityChoices();
        }
    }

    public string QualityOption { get => _qualityOption; set { if (_qualityOption != value) { _qualityOption = value; OnPropertyChanged(); } } }
    public string Status { get => _status; set { if (_status != value) { _status = value; OnPropertyChanged(); } } }
    public double Progress { get => _progress; set { if (Math.Abs(_progress - value) > 0.05) { _progress = value; OnPropertyChanged(); } } }
    public string StageText { get => _stageText; set { if (_stageText != value) { _stageText = value; OnPropertyChanged(); } } }
    public string RouteText { get => _routeText; set { if (_routeText != value) { _routeText = value; OnPropertyChanged(); } } }
    public string OutputPath { get => _outputPath; set { if (_outputPath != value) { _outputPath = value; OnPropertyChanged(); } } }
    public string ErrorMessage { get => _errorMessage; set { if (_errorMessage != value) { _errorMessage = value; OnPropertyChanged(); } } }

    public bool IsRunning
    {
        get => _isRunning;
        set { if (_isRunning != value) { _isRunning = value; OnPropertyChanged(); OnPropertyChanged(nameof(RunningVisibility)); OnPropertyChanged(nameof(ConvertVisibility)); } }
    }
    public bool IsDone
    {
        get => _isDone;
        set { if (_isDone != value) { _isDone = value; OnPropertyChanged(); OnPropertyChanged(nameof(DoneVisibility)); OnPropertyChanged(nameof(ConvertVisibility)); } }
    }
    public bool HasError
    {
        get => _hasError;
        set { if (_hasError != value) { _hasError = value; OnPropertyChanged(); OnPropertyChanged(nameof(ErrorVisibility)); } }
    }

    public Visibility RunningVisibility => IsRunning ? Visibility.Visible : Visibility.Collapsed;
    public Visibility DoneVisibility => IsDone ? Visibility.Visible : Visibility.Collapsed;
    public Visibility ErrorVisibility => HasError ? Visibility.Visible : Visibility.Collapsed;
    public Visibility ConvertVisibility => (!IsRunning && !IsDone) ? Visibility.Visible : Visibility.Collapsed;

    private void UpdateQualityChoices()
    {
        QualityChoices.Clear();
        if (_targetExt == "pdf" && new[] { "png", "jpg", "webp", "bmp", "tiff", "gif", "heic", "avif" }.Contains(SrcExt))
        {
            foreach (var c in new[] { "fit", "a4", "letter" }) QualityChoices.Add(c);
            QualityOption = "fit";
        }
        else if (new[] { "mp3", "m4a", "aac", "ogg", "opus", "wma", "ac3" }.Contains(_targetExt))
        {
            foreach (var c in new[] { "320k", "192k", "128k", "96k" }) QualityChoices.Add(c);
            QualityOption = "192k";
        }
        else if (new[] { "mp4", "mkv", "webm", "mov", "avi", "flv", "wmv", "mpeg" }.Contains(_targetExt))
        {
            foreach (var c in new[] { "balanced", "high", "compact", "lossless", "copy" }) QualityChoices.Add(c);
            QualityOption = "balanced";
        }
        else
        {
            foreach (var c in new[] { "balanced", "high", "compact", "lossless" }) QualityChoices.Add(c);
            QualityOption = "balanced";
        }
    }

    public event PropertyChangedEventHandler? PropertyChanged;
    private void OnPropertyChanged([CallerMemberName] string? name = null) => PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(name));
}
