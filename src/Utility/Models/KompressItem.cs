using System.ComponentModel;
using System.Runtime.CompilerServices;
using System.Windows;

namespace Utility.Models;

public sealed class KompressItem : INotifyPropertyChanged
{
    private double _progress;
    private string _stageText = "";
    private string _outputPath = "";
    private string _resultSizeText = "";
    private string _savingsText = "";
    private string _methodText = "";
    private string _errorMessage = "";
    private bool _isRunning;
    private bool _isDone;
    private bool _hasError;
    private long _outputBytes;

    public string FilePath { get; init; } = "";
    public string FileName { get; init; } = "";
    public string Category { get; init; } = "FILE";
    public string RelativeSubDir { get; init; } = "";
    public string SourceRootName { get; init; } = "";
    public string SourceRootParent { get; init; } = "";
    public long OriginalBytes { get; init; }
    public string OriginalSizeText { get; init; } = "";
    public CancellationTokenSource? CancelSource { get; set; }

    public long OutputBytes { get => _outputBytes; set { if (_outputBytes != value) { _outputBytes = value; OnPropertyChanged(); } } }
    public double Progress { get => _progress; set { if (Math.Abs(_progress - value) > 0.05) { _progress = value; OnPropertyChanged(); } } }
    public string StageText { get => _stageText; set { if (_stageText != value) { _stageText = value; OnPropertyChanged(); } } }
    public string OutputPath { get => _outputPath; set { if (_outputPath != value) { _outputPath = value; OnPropertyChanged(); } } }
    public string ResultSizeText { get => _resultSizeText; set { if (_resultSizeText != value) { _resultSizeText = value; OnPropertyChanged(); } } }
    public string SavingsText { get => _savingsText; set { if (_savingsText != value) { _savingsText = value; OnPropertyChanged(); } } }
    public string MethodText { get => _methodText; set { if (_methodText != value) { _methodText = value; OnPropertyChanged(); } } }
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
