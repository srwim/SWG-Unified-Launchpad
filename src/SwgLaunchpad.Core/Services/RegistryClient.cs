using System.Text.Json;
using SwgLaunchpad.Core.Models;

namespace SwgLaunchpad.Core.Services;

/// <summary>
/// Fetches the moderated registry, then each server's self-hosted manifest.
/// Sources may be HTTPS URLs or local file paths (handy for development and
/// for testing a manifest before submission).
/// </summary>
public sealed class RegistryClient
{
    private static readonly JsonSerializerOptions JsonOpts = new() { PropertyNameCaseInsensitive = true };
    private readonly HttpClient _http;

    public RegistryClient(HttpClient? http = null)
    {
        _http = http ?? new HttpClient { Timeout = TimeSpan.FromSeconds(30) };
        // Browser-compatible UA prefix: some patch hosts sit behind Cloudflare
        // rules that reject bare product tokens.
        _http.DefaultRequestHeaders.UserAgent.Clear();
        _http.DefaultRequestHeaders.UserAgent.ParseAdd("Mozilla/5.0 (Windows NT 10.0; Win64; x64) SwgLaunchpad/1.0");
    }

    public async Task<ServerRegistry> GetRegistryAsync(string source, CancellationToken ct = default)
    {
        var registry = JsonSerializer.Deserialize<ServerRegistry>(await ReadSourceAsync(source, ct), JsonOpts)
            ?? throw new InvalidDataException("Registry parsed to null.");
        if (registry.RegistryVersion != 1)
            throw new InvalidDataException($"Unsupported registryVersion {registry.RegistryVersion}.");
        return registry;
    }

    public async Task<ServerManifest> GetManifestAsync(string source, CancellationToken ct = default)
    {
        var manifest = JsonSerializer.Deserialize<ServerManifest>(await ReadSourceAsync(source, ct), JsonOpts)
            ?? throw new InvalidDataException("Manifest parsed to null.");
        manifest.Validate();
        return manifest;
    }

    public async Task<FileManifest> GetFileManifestAsync(string source, CancellationToken ct = default)
    {
        var fm = JsonSerializer.Deserialize<FileManifest>(await ReadSourceAsync(source, ct), JsonOpts)
            ?? throw new InvalidDataException("File manifest parsed to null.");
        return ValidateFileManifest(fm);
    }

    /// <summary>Fetches and parses a file manifest in any supported format (see FileManifestFormats).</summary>
    public async Task<FileManifest> GetFileManifestAsync(string source, string format, CancellationToken ct = default)
    {
        if (format is FileManifestFormats.Launchpad or "" or null)
            return await GetFileManifestAsync(source, ct);

        var text = await ReadSourceAsync(source, ct);
        var fm = format switch
        {
            FileManifestFormats.Required2 => ParseRequired2(text),
            FileManifestFormats.Roc => ParseRoc(text),
            FileManifestFormats.SwgLegends => ParseSwgLegends(text, source),
            _ => throw new InvalidDataException($"Unknown file manifest format '{format}'."),
        };
        return ValidateFileManifest(fm);
    }

    /// <summary>SWGEmu Launchpad Enhanced format: one "path;size;MD5" per line.</summary>
    private static FileManifest ParseRequired2(string text)
    {
        var fm = new FileManifest();
        foreach (var raw in text.Split('\n'))
        {
            var line = raw.Trim();
            if (line.Length == 0 || line.StartsWith('#')) continue;
            var parts = line.Split(';');
            if (parts.Length < 3 || !long.TryParse(parts[1], out var size))
                throw new InvalidDataException($"required2 line is malformed: '{line}'");
            fm.Files.Add(new ManifestFile { Path = parts[0].Trim(), Size = size, Md5 = parts[2].Trim() });
        }
        return fm;
    }

    /// <summary>
    /// RoC-Launcher-family format: {"required":[{name,size,md5,url}]} or a bare
    /// array. Entries with size 0 / md5 "0" (their launchers' "download only if
    /// missing" markers, e.g. SWGEmu.exe) become presence-only entries here.
    /// </summary>
    private static FileManifest ParseRoc(string text)
    {
        using var doc = JsonDocument.Parse(text);
        var root = doc.RootElement.ValueKind == JsonValueKind.Object &&
                   doc.RootElement.TryGetProperty("required", out var req)
            ? req : doc.RootElement;
        if (root.ValueKind != JsonValueKind.Array)
            throw new InvalidDataException("roc manifest has no file array.");

        var fm = new FileManifest();
        foreach (var e in root.EnumerateArray())
        {
            var name = e.TryGetProperty("name", out var n) ? n.GetString() ?? "" : "";
            long size = e.TryGetProperty("size", out var s) && s.TryGetInt64(out var sv) ? sv : 0;
            var md5 = e.TryGetProperty("md5", out var m) && m.ValueKind == JsonValueKind.String ? m.GetString() ?? "" : "";
            var url = e.TryGetProperty("url", out var u) && u.ValueKind == JsonValueKind.String ? u.GetString() ?? "" : "";
            if (!Uri.TryCreate(url, UriKind.Absolute, out var abs) ||
                (abs.Scheme != Uri.UriSchemeHttp && abs.Scheme != Uri.UriSchemeHttps))
                url = ""; // relative or junk URL — fall back to baseUrl + path
            if (md5.Length != 32) { md5 = ""; size = 0; } // presence-only
            fm.Files.Add(new ManifestFile { Path = name, Size = size, Md5 = md5, Url = url });
        }
        return fm;
    }

    /// <summary>
    /// SWG Legends launcher manifest: {"patches":{"&lt;key&gt;":{name,type,path,size,checksum}}}.
    /// "folder" entries are directory markers (created on demand) and are skipped;
    /// "file" entries carry an MD5 checksum and download individually from the
    /// server's download.php endpoint, derived from the manifest URL.
    /// </summary>
    private static FileManifest ParseSwgLegends(string text, string source)
    {
        using var doc = JsonDocument.Parse(text);
        if (!doc.RootElement.TryGetProperty("patches", out var patches) ||
            patches.ValueKind != JsonValueKind.Object)
            throw new InvalidDataException("swglegends manifest has no 'patches' object.");

        var downloadBase = DeriveSwgLegendsDownloadBase(source);

        var fm = new FileManifest();
        foreach (var prop in patches.EnumerateObject())
        {
            var e = prop.Value;
            var type = e.TryGetProperty("type", out var t) ? t.GetString() : "file";
            if (!string.Equals(type, "file", StringComparison.OrdinalIgnoreCase)) continue; // folder marker
            var path = e.TryGetProperty("path", out var p) ? p.GetString() ?? "" : "";
            var md5 = e.TryGetProperty("checksum", out var c) ? c.GetString() ?? "" : "";
            long size = e.TryGetProperty("size", out var s) && s.TryGetInt64(out var sv) ? sv : 0;
            if (path.Length == 0 || md5.Length != 32) continue;
            var relPath = path.Replace('\\', '/');
            var url = downloadBase + Uri.EscapeDataString(relPath).Replace("%2F", "/");
            fm.Files.Add(new ManifestFile { Path = relPath, Size = size, Md5 = md5, Url = url });
        }
        return fm;
    }

    /// <summary>Turns …/manifest.php into …/download.php?file= (the paired download endpoint).</summary>
    private static string DeriveSwgLegendsDownloadBase(string manifestUrl)
    {
        var idx = manifestUrl.LastIndexOf('/');
        var dir = idx >= 0 ? manifestUrl[..(idx + 1)] : manifestUrl;
        return dir + "download.php?file=";
    }

    private static FileManifest ValidateFileManifest(FileManifest fm)
    {
        foreach (var f in fm.Files)
        {
            // Presence-only entries (no hash) are legal only with size 0:
            // "make sure this file exists", never "overwrite unverified".
            var hashOk = f.Sha256.Length == 64 || f.Md5.Length == 32 ||
                         (f.ExpectedHash.Length == 0 && f.Size == 0);
            if (string.IsNullOrWhiteSpace(f.Path) || !hashOk || f.Size < 0)
                throw new InvalidDataException($"File manifest entry '{f.Path}' is malformed.");
        }
        return fm;
    }

    private async Task<string> ReadSourceAsync(string source, CancellationToken ct)
    {
        if (Uri.TryCreate(source, UriKind.Absolute, out var uri) &&
            (uri.Scheme == Uri.UriSchemeHttp || uri.Scheme == Uri.UriSchemeHttps))
        {
            return await _http.GetStringAsync(uri, ct);
        }
        return await File.ReadAllTextAsync(source, ct);
    }
}
