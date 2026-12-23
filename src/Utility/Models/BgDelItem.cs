using System.ComponentModel;
using System.Runtime.CompilerServices;
using System.Windows;

namespace Utility.Models;

public sealed class BgDelItem : INotifyPropertyChanged
{
    private string _status = "Ready";
    private double _progress;
    private string _stageText = "";
    private string _outputPath = "";
    private string _detailText = "";
    private string _errorMessage = "";
    private bool _isRunning;
    private bool _isDone;
    private bool _hasError;

    public string FilePath { get; init; } = "";
    public string FileName { get; init; } = "";
    public string SizeText { get; init; } = "";
    public CancellationTokenSource? CancelSource { get; set; }

    public string Status { get => _status; set { if (_status != value) { _status = value; OnPropertyChanged(); } } }
    public double Progress { get => _progress; set { if (Math.Abs(_progress - value) > 0.05) { _progress = value; OnPropertyChanged(); } } }
    public string StageText { get => _stageText; set { if (_stageText != value) { _stageText = value; OnPropertyChanged(); } } }
    public string OutputPath { get => _outputPath; set { if (_outputPath != value) { _outputPath = value; OnPropertyChanged(); } } }
    public string DetailText { get => _detailText; set { if (_detailText != value) { _detailText = value; OnPropertyChanged(); } } }
    public string ErrorMessage { get => _errorMessage; set { if (_errorMessage != value) { _errorMessage = value; OnPropertyChanged(); } } }

    public bool IsRunning
    {
        get => _isRunning;
        set { if (_isRunning != value) { _isRunning = value; OnPropertyChanged(); OnPropertyChanged(nameof(RunningVisibility)); OnPropertyChanged(nameof(RunVisibility)); } }
    }
    public bool IsDone
    {
        get => _isDone;
        set { if (_isDone != value) { _isDone = value; OnPropertyChanged(); OnPropertyChanged(nameof(DoneVisibility)); OnPropertyChanged(nameof(RunVisibility)); } }
    }
    public bool HasError
    {
        get => _hasError;
        set { if (_hasError != value) { _hasError = value; OnPropertyChanged(); OnPropertyChanged(nameof(ErrorVisibility)); } }
    }

    public Visibility RunningVisibility => IsRunning ? Visibility.Visible : Visibility.Collapsed;
    public Visibility DoneVisibility => IsDone ? Visibility.Visible : Visibility.Collapsed;
    public Visibility ErrorVisibility => HasError ? Visibility.Visible : Visibility.Collapsed;
    public Visibility RunVisibility => (!IsRunning && !IsDone) ? Visibility.Visible : Visibility.Collapsed;

    public event PropertyChangedEventHandler? PropertyChanged;
    private void OnPropertyChanged([CallerMemberName] string? name = null) => PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(name));
}
