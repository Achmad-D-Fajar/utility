using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;

namespace Utility.Services;

public sealed class PythonBridge
{
    public string ProjectRoot { get; }
    public string PythonExe { get; }
    public string CliScript { get; }

    public PythonBridge()
    {
        ProjectRoot = FindProjectRoot();
        var venvPy = Path.Combine(ProjectRoot, ".venv", "Scripts", "python.exe");
        PythonExe = File.Exists(venvPy) ? venvPy : "python";
        CliScript = Path.Combine(ProjectRoot, "backend", "cli.py");
    }

    private static string FindProjectRoot()
    {
        var envRoot = Environment.GetEnvironmentVariable("UTILITY_ROOT");
        if (!string.IsNullOrWhiteSpace(envRoot) && File.Exists(Path.Combine(envRoot, "backend", "cli.py")))
            return envRoot;

        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        while (dir is not null)
        {
            if (File.Exists(Path.Combine(dir.FullName, "backend", "cli.py")))
                return dir.FullName;
            dir = dir.Parent;
        }
        return AppContext.BaseDirectory;
    }

    public async Task<JsonDocument?> RunSingleAsync(IEnumerable<string> args, CancellationToken ct = default)
    {
        JsonDocument? last = null;
        await StreamAsync(args, doc =>
        {
            last?.Dispose();
            last = doc;
        }, ct);
        return last;
    }

    public async Task StreamAsync(IEnumerable<string> args, Action<JsonDocument> onEvent, CancellationToken ct = default)
    {
        var psi = new ProcessStartInfo
        {
            FileName = PythonExe,
            WorkingDirectory = ProjectRoot,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8
        };
        psi.ArgumentList.Add("-u");
        psi.ArgumentList.Add(CliScript);
        foreach (var a in args) psi.ArgumentList.Add(a);

        using var proc = new Process { StartInfo = psi };
        proc.Start();

        using var reg = ct.Register(() =>
        {
            try { if (!proc.HasExited) proc.Kill(entireProcessTree: true); } catch { }
        });

        var errTask = proc.StandardError.ReadToEndAsync();
        while (true)
        {
            var line = await proc.StandardOutput.ReadLineAsync();
            if (line is null) break;
            if (string.IsNullOrWhiteSpace(line)) continue;
            try { onEvent(JsonDocument.Parse(line)); } catch { }
        }

        await proc.WaitForExitAsync(CancellationToken.None);
        await errTask;
        if (ct.IsCancellationRequested)
            throw new OperationCanceledException("Cancelled by user.");
    }
}
