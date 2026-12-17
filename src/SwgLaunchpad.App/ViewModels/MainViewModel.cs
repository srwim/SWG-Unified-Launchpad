using System.Collections.ObjectModel;
using System.Diagnostics;
using System.IO;
using System.Windows;
using SwgLaunchpad.Core;
using SwgLaunchpad.Core.Models;
using SwgLaunchpad.Core.Services;

namespace SwgLaunchpad.App.ViewModels;

public sealed class MainViewModel : ViewModelBase
{
    private readonly LaunchpadPaths _paths = LaunchpadPaths.Default();
    private readonly RegistryClient _registryClient = new();
    private readonly LaunchService _launchService = new();
    private readonly NewsService _newsService = new();
    private readonly PopulationService _populationService = new();
    private readonly ServerInstaller _installer;
    private readonly List<ServerViewModel> _allServers = new();
    private LauncherSettings _settings;

    public ObservableCollection<ServerViewModel> Servers { get; } = new();
    public ObservableCollection<string> EraFilters { get; } = new() { "All eras" };

    public MainViewModel()
    {
        _installer = new ServerInstaller(_paths, _registryClient, new PatchService());
        _settings = LauncherSettings.Load(_paths.SettingsFile);
        _baseClientPath = Directory.Exists(_paths.BaseClientDir) ? _paths.BaseClientDir : (_settings.BaseClientSource ?? "");
        _registrySource = _settings.RegistrySource;
        RefreshCommand = new RelayCommand(async () => await LoadAsync(), () => !IsLoading);
        SaveBasePathCommand = new RelayCommand(async () => await SaveBasePathAsync());
        AddServerCommand = new RelayCommand(AddServer);
        CheckForUpdatesCommand = new RelayCommand(async () => await CheckForUpdatesAsync());
        RestoreHiddenCommand = new RelayCommand(RestoreHidden); // button only visible when HasHiddenServers
    }

    public LauncherSettings Settings => _settings;
    public string SettingsFile => _paths.SettingsFile;

    private string _registrySource;
    public string RegistrySource
    {
        get => _registrySource;
        set { if (Set(ref _registrySource, value)) { _settings.RegistrySource = value; _settings.Save(_paths.SettingsFile); } }
    }

    private string _baseClientPath;
    /// <summary>Folder containing a clean SWG 14.1 install; imported as the shared base.</summary>
    public string BaseClientPath { get => _baseClientPath; set => Set(ref _baseClientPath, value); }

    public bool BaseClientReady => Directory.Exists(_paths.BaseClientDir) &&
                                   Directory.EnumerateFiles(_paths.BaseClientDir).Any();

    private string _statusBar = "";
    public string StatusBar { get => _statusBar; set => Set(ref _statusBar, value); }

    private string _selectedEra = "All eras";
    public string SelectedEra
    {
        get => _selectedEra;
        set { if (Set(ref _selectedEra, value)) ApplyFilter(); }
    }

    private bool _isLoading;
    public bool IsLoading
    {
        get => _isLoading;
        set { if (Set(ref _isLoading, value)) RefreshCommand.RaiseCanExecuteChanged(); }
    }

    public RelayCommand RefreshCommand { get; }
    public RelayCommand SaveBasePathCommand { get; }
    public RelayCommand AddServerCommand { get; }
    public RelayCommand CheckForUpdatesCommand { get; }
    public RelayCommand RestoreHiddenCommand { get; }

    public string LauncherVersionLabel =>
        $"Launcher v{UpdateService.CurrentVersion()}  ·  r/swg community project";

    public async Task LoadAsync()
    {
        IsLoading = true;
        _allServers.Clear();
        Servers.Clear();
        StatusBar = "Loading server registry…";
        int failed = 0;

        // 1. Moderated registry (online), falling back to the registry bundled
        //    with the launcher, then per-entry to bundled manifests.
        var bundledRegistry = Path.Combine(AppContext.BaseDirectory, "registry", "registry.json");
        var bundledManifests = Path.Combine(AppContext.BaseDirectory, "registry", "manifests");
        try
        {
            ServerRegistry registry;
            try
            {
                registry = await _registryClient.GetRegistryAsync(RegistrySource);
            }
            catch when (File.Exists(bundledRegistry))
            {
                registry = await _registryClient.GetRegistryAsync(bundledRegistry);
                StatusBar = "Online registry unreachable — using the server list bundled with the launcher.";
            }

            foreach (var entry in registry.Servers.Where(s => s.Status == "verified"))
            {
                if (_settings.HiddenServerIds.Contains(entry.ServerId, StringComparer.OrdinalIgnoreCase))
                    continue;
                var vm = await TryLoadServerAsync(entry.ManifestUrl, isCustom: false, expectedId: entry.ServerId);
                if (vm is null)
                {
                    var local = Path.Combine(bundledManifests, entry.ServerId + ".json");
                    if (File.Exists(local))
                        vm = await TryLoadServerAsync(local, isCustom: false, expectedId: entry.ServerId);
                }
                if (vm is null) failed++;
            }
        }
        catch (Exception ex)
        {
            StatusBar = "Could not load registry: " + ex.Message;
        }

        // 2. User-added servers
        foreach (var source in _settings.CustomManifestSources.ToList())
        {
            var vm = await TryLoadServerAsync(source, isCustom: true);
            if (vm is null) failed++;
        }

        RebuildEraFilters();
        ApplyFilter();
        Raise(nameof(HiddenCount));
        Raise(nameof(HasHiddenServers));
        StatusBar = $"{_allServers.Count} server(s)" +
                    (failed > 0 ? $" — {failed} unreachable" : "") +
                    (HiddenCount > 0 ? $" — {HiddenCount} hidden" : "") +
                    DiskUsageSuffix();
        IsLoading = false;
    }

    private string? _loadError; // why the last TryLoadServerAsync returned null

    private async Task<ServerViewModel?> TryLoadServerAsync(string source, bool isCustom, string? expectedId = null)
    {
        try
        {
            // A local override (✎ edit) replaces the fetched manifest entirely —
            // it also keeps the server usable offline and lets users fix stale data.
            var manifest = expectedId is not null ? LoadOverride(expectedId) : null;
            var hasOverride = manifest is not null;
            manifest ??= await _registryClient.GetManifestAsync(source);
            if (!hasOverride && LoadOverride(manifest.ServerId) is { } ov) { manifest = ov; hasOverride = true; }

            if (expectedId is not null && manifest.ServerId != expectedId) return null; // identity mismatch
            if (_allServers.Any(s => s.Manifest.ServerId == manifest.ServerId))
            {
                _loadError = $"{manifest.Name} ({manifest.ServerId}) is already in your list.";
                return null;
            }
            var vm = new ServerViewModel(manifest, source, isCustom, _paths, _installer,
                _launchService, _newsService, _populationService, hasOverride);
            vm.RemoveRequested += RemoveCustomServer;
            vm.EditRequested += EditServer;
            vm.DeleteRequested += DeleteRegistryServer;
            vm.MoveRequested += MoveServer;
            _allServers.Add(vm);
            return vm;
        }
        catch (Exception ex)
        {
            _loadError = ex.Message;
            return null;
        }
    }

    private ServerManifest? LoadOverride(string serverId)
    {
        try
        {
            var file = _paths.OverrideFile(serverId);
            if (!File.Exists(file)) return null;
            var manifest = System.Text.Json.JsonSerializer.Deserialize<ServerManifest>(
                File.ReadAllText(file), new System.Text.Json.JsonSerializerOptions { PropertyNameCaseInsensitive = true });
            if (manifest is null || manifest.ServerId != serverId) return null;
            manifest.Validate();
            return manifest;
        }
        catch
        {
            return null; // corrupt override — fall back to the fetched manifest
        }
    }

    /// <summary>Add a server from a manifest URL the user pasted (or a local file for testing).</summary>
    private async void AddServer()
    {
        var dialog = new AddServerWindow { Owner = System.Windows.Application.Current.MainWindow };
        if (dialog.ShowDialog() != true || string.IsNullOrWhiteSpace(dialog.ManifestSource)) return;

        var source = dialog.ManifestSource.Trim();
        var saved = _settings.CustomManifestSources.Contains(source, StringComparer.OrdinalIgnoreCase);
        if (saved && _allServers.Any(s => string.Equals(s.Source, source, StringComparison.OrdinalIgnoreCase)))
        {
            StatusBar = "That server is already in your list.";
            return;
        }
        // saved but not loaded (unreachable at startup): retry the load below

        StatusBar = "Checking manifest…";
        _loadError = null;
        var vm = await TryLoadServerAsync(source, isCustom: true);
        if (vm is null)
        {
            StatusBar = "Could not add server: " + (_loadError ?? "unknown error");
            return;
        }

        if (!saved)
        {
            _settings.CustomManifestSources.Add(source);
            _settings.Save(_paths.SettingsFile);
        }
        RebuildEraFilters();
        ApplyFilter();
        StatusBar = $"Added {vm.Name}.";
    }

    private void RemoveCustomServer(ServerViewModel vm)
    {
        if (MessageBox.Show($"Remove {vm.Name} from your list?\n\nInstalled files stay on disk.",
                "Remove server", MessageBoxButton.YesNo, MessageBoxImage.Question) != MessageBoxResult.Yes)
            return;
        _settings.CustomManifestSources.RemoveAll(s => string.Equals(s, vm.Source, StringComparison.OrdinalIgnoreCase));
        _settings.Save(_paths.SettingsFile);
        _allServers.Remove(vm);
        Servers.Remove(vm);
        StatusBar = $"Removed {vm.Name}. Installed files were kept ({vm.ServerDir}).";
    }

    /// <summary>Delete a registry-listed server: hide it locally (restorable), never touches disk.</summary>
    private void DeleteRegistryServer(ServerViewModel vm)
    {
        if (MessageBox.Show($"Remove {vm.Name} from your list?\n\nInstalled files stay on disk, and you can bring " +
                "the server back any time with \"Restore hidden\".",
                "Remove server", MessageBoxButton.YesNo, MessageBoxImage.Question) != MessageBoxResult.Yes)
            return;
        if (!_settings.HiddenServerIds.Contains(vm.Manifest.ServerId, StringComparer.OrdinalIgnoreCase))
            _settings.HiddenServerIds.Add(vm.Manifest.ServerId);
        _settings.Save(_paths.SettingsFile);
        _allServers.Remove(vm);
        Servers.Remove(vm);
        Raise(nameof(HiddenCount));
        Raise(nameof(HasHiddenServers));
        StatusBar = $"Hid {vm.Name}. Use \"Restore hidden\" to bring hidden servers back.";
    }

    public int HiddenCount => _settings.HiddenServerIds.Count;
    public bool HasHiddenServers => HiddenCount > 0;

    private async void RestoreHidden()
    {
        _settings.HiddenServerIds.Clear();
        _settings.Save(_paths.SettingsFile);
        await LoadAsync();
    }

    /// <summary>Open the ✎ editor; saved edits become a local override, reset deletes it.</summary>
    private async void EditServer(ServerViewModel vm)
    {
        var window = new EditServerWindow(vm.Manifest, vm.HasOverride)
        {
            Owner = System.Windows.Application.Current.MainWindow,
        };
        if (window.ShowDialog() != true) return;

        try
        {
            if (window.ResetRequested)
            {
                File.Delete(_paths.OverrideFile(vm.Manifest.ServerId));
                StatusBar = $"{vm.Name}: local edits removed — using the published manifest again.";
            }
            else if (window.EditedManifest is { } edited)
            {
                Directory.CreateDirectory(_paths.OverridesDir);
                File.WriteAllText(_paths.OverrideFile(edited.ServerId),
                    System.Text.Json.JsonSerializer.Serialize(edited,
                        new System.Text.Json.JsonSerializerOptions { WriteIndented = true }));
                StatusBar = $"{edited.Name}: local edits saved. They apply only on this PC until the operator updates the registry.";
            }
        }
        catch (Exception ex)
        {
            StatusBar = "Could not save edits: " + ex.Message;
            return;
        }
        await LoadAsync();
    }

    /// <summary>Manual reorder (▲▼). Seeds the saved order from the current view on first use.</summary>
    private void MoveServer(ServerViewModel vm, int delta)
    {
        if (_settings.ServerOrder.Count == 0)
            _settings.ServerOrder = _allServers
                .OrderByDescending(s => s.IsInstalled).ThenBy(s => s.Name)
                .Select(s => s.Manifest.ServerId).ToList();

        // Make sure every current server is present (new arrivals go to the end).
        foreach (var s in _allServers)
            if (!_settings.ServerOrder.Contains(s.Manifest.ServerId, StringComparer.OrdinalIgnoreCase))
                _settings.ServerOrder.Add(s.Manifest.ServerId);

        // Swap with the neighbor in the *visible* (filtered) list so the button
        // always does what it looks like it does, even with an era filter on.
        var visible = Servers.ToList();
        var i = visible.IndexOf(vm);
        var j = i + delta;
        if (i < 0 || j < 0 || j >= visible.Count) return;

        var order = _settings.ServerOrder;
        int a = order.FindIndex(id => id.Equals(vm.Manifest.ServerId, StringComparison.OrdinalIgnoreCase));
        int b = order.FindIndex(id => id.Equals(visible[j].Manifest.ServerId, StringComparison.OrdinalIgnoreCase));
        if (a < 0 || b < 0) return;
        (order[a], order[b]) = (order[b], order[a]);

        _settings.Save(_paths.SettingsFile);
        ApplyFilter();
    }

    private int OrderIndex(ServerViewModel vm)
    {
        var i = _settings.ServerOrder.FindIndex(
            id => id.Equals(vm.Manifest.ServerId, StringComparison.OrdinalIgnoreCase));
        return i < 0 ? int.MaxValue : i;
    }

    private void RebuildEraFilters()
    {
        var selected = SelectedEra;
        EraFilters.Clear();
        EraFilters.Add("All eras");
        foreach (var era in _allServers.Select(s => s.Era).Where(e => !string.IsNullOrWhiteSpace(e)).Distinct().OrderBy(e => e))
            EraFilters.Add(era);
        _selectedEra = EraFilters.Contains(selected) ? selected : "All eras";
        Raise(nameof(SelectedEra));
    }

    private void ApplyFilter()
    {
        Servers.Clear();
        var filtered = _allServers.Where(s => SelectedEra == "All eras" || s.Era == SelectedEra);
        var sorted = _settings.ServerOrder.Count > 0
            ? filtered.OrderBy(OrderIndex).ThenByDescending(s => s.IsInstalled).ThenBy(s => s.Name)
            : filtered.OrderByDescending(s => s.IsInstalled).ThenBy(s => s.Name);
        foreach (var vm in sorted)
            Servers.Add(vm);
    }

    private async Task CheckForUpdatesAsync()
    {
        StatusBar = "Checking for updates…";
        var info = await UpdateService.CheckAsync();
        if (info is null)
        {
            StatusBar = "Could not reach GitHub — check your internet connection.";
            return;
        }
        if (info.Error is not null)
        {
            StatusBar = info.Error;
            return;
        }
        if (info.UpdateAvailable)
        {
            var msg = $"A new version is available!\n\nCurrent: v{info.CurrentVersion}\nLatest:  v{info.LatestVersion}" +
                      (string.IsNullOrWhiteSpace(info.ReleaseNotes) ? "" : $"\n\n{info.ReleaseNotes}") +
                      "\n\nOpen the download page?";
            if (MessageBox.Show(msg, "Update available", MessageBoxButton.YesNo,
                    MessageBoxImage.Information) == MessageBoxResult.Yes)
                Process.Start(new ProcessStartInfo(info.DownloadUrl) { UseShellExecute = true });
        }
        else
        {
            StatusBar = $"You are on the latest version (v{info.CurrentVersion}).";
        }
    }

    private string DiskUsageSuffix()
    {
        try
        {
            if (!Directory.Exists(_paths.InstallRoot)) return "";
            // Hard links share storage; counting servers\ alone still gives a useful upper bound.
            long bytes = Directory.EnumerateFiles(_paths.ServersDir, "*", SearchOption.AllDirectories)
                .Sum(f => new FileInfo(f).Length);
            return bytes > 0 ? $"  •  {bytes / (double)(1L << 30):F1} GB in game folders" : "";
        }
        catch { return ""; }
    }

    /// <summary>
    /// Imports the user's clean SWG client as the shared base (one-time copy
    /// into {InstallRoot}\base so future hard links live on one volume).
    /// </summary>
    private async Task SaveBasePathAsync()
    {
        try
        {
            var src = Path.GetFullPath(BaseClientPath);
            var dst = Path.GetFullPath(_paths.BaseClientDir);
            if (!Directory.Exists(src)) { StatusBar = "Base client folder not found."; return; }

            // Sanity check: a real SWG install has .tre archives.
            if (!Directory.EnumerateFiles(src, "*.tre").Any())
            {
                StatusBar = "That folder doesn't look like a SWG client (no .tre files found).";
                return;
            }

            if (!string.Equals(src, dst, StringComparison.OrdinalIgnoreCase))
            {
                StatusBar = "Importing base client (one-time copy)…";
                // Clients run to tens of GB — keep the UI alive during the copy.
                await Task.Run(() =>
                {
                    foreach (var file in Directory.EnumerateFiles(src, "*", SearchOption.AllDirectories))
                    {
                        var rel = Path.GetRelativePath(src, file);
                        var dest = Path.Combine(dst, rel);
                        if (File.Exists(dest)) continue;
                        Directory.CreateDirectory(Path.GetDirectoryName(dest)!);
                        File.Copy(file, dest);
                    }
                });
            }
            _settings.BaseClientSource = src;
            _settings.Save(_paths.SettingsFile);
            BaseClientPath = dst;
            Raise(nameof(BaseClientReady));
            StatusBar = "Base client ready.";
        }
        catch (Exception ex)
        {
            StatusBar = "Base import failed: " + ex.Message;
        }
    }
}
