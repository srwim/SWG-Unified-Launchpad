using SwgLaunchpad.Core.Models;

namespace SwgLaunchpad.Core.Services;

/// <summary>Thrown when a server's file manifest can't be fetched or parsed —
/// almost always because the operator hasn't published patch data yet.</summary>
public sealed class PatchDataUnavailableException : Exception
{
    public string ServerName { get; }
    public string ManifestUrl { get; }

    public PatchDataUnavailableException(string serverName, string manifestUrl, Exception inner)
        : base($"No usable patch data at {manifestUrl}: {inner.Message}", inner)
    {
        ServerName = serverName;
        ManifestUrl = manifestUrl;
    }
}

/// <summary>
/// Orchestrates the full install/update flow for one server:
/// base hard-link → fetch file manifest → diff → download → login config.
/// </summary>
public sealed class ServerInstaller
{
    private readonly LaunchpadPaths _paths;
    private readonly RegistryClient _registryClient;
    private readonly PatchService _patchService;
    private readonly GameFolderService _folderService = new();

    public ServerInstaller(LaunchpadPaths paths, RegistryClient registryClient, PatchService patchService)
    {
        _paths = paths;
        _registryClient = registryClient;
        _patchService = patchService;
    }

    public async Task InstallOrUpdateAsync(
        ServerManifest manifest,
        bool verifyAll = false,
        IProgress<PatchProgress>? progress = null,
        IProgress<string>? status = null,
        CancellationToken ct = default)
    {
        _paths.EnsureCreated();
        var serverDir = _paths.ServerDir(manifest.ServerId);

        status?.Report("Preparing game folder…");
        _folderService.PrepareServerFolder(_paths.BaseClientDir, serverDir);

        status?.Report("Fetching file manifest…");
        FileManifest fileManifest;
        try
        {
            fileManifest = await _registryClient.GetFileManifestAsync(
                manifest.Files.FileManifestUrl, manifest.Files.Format, ct);

            // Union in any base/extra manifests; the primary wins on collisions.
            foreach (var extraUrl in manifest.Files.ExtraManifestUrls)
            {
                var extra = await _registryClient.GetFileManifestAsync(extraUrl, manifest.Files.Format, ct);
                var have = new HashSet<string>(fileManifest.Files.Select(f => f.Path), StringComparer.OrdinalIgnoreCase);
                fileManifest.Files.AddRange(extra.Files.Where(f => !have.Contains(f.Path)));
            }
        }
        catch (OperationCanceledException) { throw; }
        catch (Exception ex)
        {
            // The most common state in the wild: the operator hasn't published
            // (or has moved) their patch data. Surface it as its own condition
            // so the UI can explain instead of dumping an HTTP error.
            throw new PatchDataUnavailableException(manifest.Name, manifest.Files.FileManifestUrl, ex);
        }

        status?.Report("Checking files…");
        var cache = HashCache.Load(_paths.HashCacheFile(manifest.ServerId));
        var needed = await _patchService.PlanAsync(serverDir, fileManifest, cache, ignoreCache: verifyAll, ct);
        cache.Save();

        if (needed.Count > 0)
        {
            status?.Report($"Downloading {needed.Count} file(s)…");
            await _patchService.ExecuteAsync(serverDir, manifest.Files.BaseUrl, needed, cache, progress, ct);
        }

        status?.Report("Writing login configuration…");
        LoginConfigWriter.Apply(serverDir, manifest);

        status?.Report("Up to date");
    }
}
