using System.ComponentModel;
using System.Runtime.CompilerServices;
using System.Windows;

namespace Utility.Models;

public sealed class GrappostItem : INotifyPropertyChanged
{
    private string _title = "";
    private string _engine = "";
    private string _status = "Queued";
    private double _progress;
    private string _stageText = "Queued";
    private string _metaText = "";
    private string _folder = "";
    private string _errorMessage = "";
    private bool _isRunning;
    private bool _isDone;
    private bool _hasError;

    public string Url { get; init; } = "";
    public string PlatformLabel { get; init; } = "Web";
    public string Mode { get; init; } = "video";
    public string OptionsJson { get; init; } = "{}";
    public List<string> Files { get; } = [];
    public CancellationTokenSource? CancelSource { get; set; }

    public string Title { get => _title; set { if (_title != value) { _title = value; OnPropertyChanged(); } } }
    public string Engine { get => _engine; set { if (_engine != value) { _engine = value; OnPropertyChanged(); } } }
    public string Status { get => _status; set { if (_status != value) { _status = value; OnPropertyChanged(); } } }
    public double Progress { get => _progress; set { if (Math.Abs(_progress - value) > 0.05) { _progress = value; OnPropertyChanged(); } } }
    public string StageText { get => _stageText; set { if (_stageText != value) { _stageText = value; OnPropertyChanged(); } } }
    public string MetaText { get => _metaText; set { if (_metaText != value) { _metaText = value; OnPropertyChanged(); } } }
    public string Folder { get => _folder; set { if (_folder != value) { _folder = value; OnPropertyChanged(); } } }
    public string ErrorMessage { get => _errorMessage; set { if (_errorMessage != value) { _errorMessage = value; OnPropertyChanged(); } } }

    public bool IsRunning
    {
        get => _isRunning;
        set { if (_isRunning != value) { _isRunning = value; OnPropertyChanged(); OnPropertyChanged(nameof(RunningVisibility)); OnPropertyChanged(nameof(RetryVisibility)); } }
    }
    public bool IsDone
    {
        get => _isDone;
        set { if (_isDone != value) { _isDone = value; OnPropertyChanged(); OnPropertyChanged(nameof(DoneVisibility)); OnPropertyChanged(nameof(RetryVisibility)); } }
    }
    public bool HasError
    {
        get => _hasError;
        set { if (_hasError != value) { _hasError = value; OnPropertyChanged(); OnPropertyChanged(nameof(ErrorVisibility)); OnPropertyChanged(nameof(RetryVisibility)); } }
    }

    public Visibility RunningVisibility => IsRunning ? Visibility.Visible : Visibility.Collapsed;
    public Visibility DoneVisibility => IsDone ? Visibility.Visible : Visibility.Collapsed;
    public Visibility ErrorVisibility => HasError ? Visibility.Visible : Visibility.Collapsed;
    public Visibility RetryVisibility => (!IsRunning && !IsDone) ? Visibility.Visible : Visibility.Collapsed;

    public event PropertyChangedEventHandler? PropertyChanged;
    private void OnPropertyChanged([CallerMemberName] string? name = null) => PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(name));
}
