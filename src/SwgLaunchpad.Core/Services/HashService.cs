using System.Security.Cryptography;
using System.Text.Json;

namespace SwgLaunchpad.Core.Services;

public static class HashService
{
    public static Task<string> ComputeSha256Async(string filePath, CancellationToken ct = default) =>
        ComputeAsync(filePath, Models.HashAlgo.Sha256, ct);

    public static async Task<string> ComputeAsync(string filePath, Models.HashAlgo algo, CancellationToken ct = default)
    {
        await using var stream = new FileStream(filePath, FileMode.Open, FileAccess.Read, FileShare.Read,
            bufferSize: 1 << 20, useAsync: true);
        var hash = algo == Models.HashAlgo.Md5
            ? await MD5.HashDataAsync(stream, ct)
            : await SHA256.HashDataAsync(stream, ct);
        return Convert.ToHexString(hash).ToLowerInvariant();
    }
}

/// <summary>
/// Per-server cache of file hashes so a verify pass doesn't re-hash gigabytes.
/// A cached hash is trusted only while the file's size and mtime are unchanged.
/// </summary>
public sealed class HashCache
{
    /// <summary>Algo names the algorithm of the stored hash ("sha256" or "md5"); the
    /// hash property keeps its historical name so existing caches deserialize cleanly.</summary>
    public sealed record Entry(long Size, long LastWriteUtcTicks, string Sha256, string Algo = "sha256");

    private readonly string _cacheFile;
    private readonly Dictionary<string, Entry> _entries;

    private HashCache(string cacheFile, Dictionary<string, Entry> entries)
    {
        _cacheFile = cacheFile;
        _entries = entries;
    }

    public static HashCache Load(string cacheFile)
    {
        try
        {
            if (File.Exists(cacheFile))
            {
                var loaded = JsonSerializer.Deserialize<Dictionary<string, Entry>>(File.ReadAllText(cacheFile));
                if (loaded is not null) return new HashCache(cacheFile, loaded);
            }
        }
        catch
        {
            // A corrupt cache is not an error; we just re-hash.
        }
        return new HashCache(cacheFile, new Dictionary<string, Entry>(StringComparer.OrdinalIgnoreCase));
    }

    /// <summary>Returns the file's hash, from cache when safe, hashing otherwise.</summary>
    public async Task<string> GetHashAsync(string serverDir, string relativePath,
        Models.HashAlgo algo = Models.HashAlgo.Sha256, CancellationToken ct = default)
    {
        var fullPath = Path.Combine(serverDir, relativePath);
        var info = new FileInfo(fullPath);
        var algoName = AlgoName(algo);
        if (_entries.TryGetValue(relativePath, out var e) &&
            e.Size == info.Length &&
            e.LastWriteUtcTicks == info.LastWriteTimeUtc.Ticks &&
            string.Equals(e.Algo, algoName, StringComparison.OrdinalIgnoreCase))
        {
            return e.Sha256;
        }

        var hash = await HashService.ComputeAsync(fullPath, algo, ct);
        Record(relativePath, info.Length, info.LastWriteTimeUtc, hash, algo);
        return hash;
    }

    public void Record(string relativePath, long size, DateTime lastWriteUtc, string hash,
        Models.HashAlgo algo = Models.HashAlgo.Sha256)
    {
        lock (_entries)
        {
            _entries[relativePath] = new Entry(size, lastWriteUtc.Ticks, hash, AlgoName(algo));
        }
    }

    private static string AlgoName(Models.HashAlgo algo) => algo == Models.HashAlgo.Md5 ? "md5" : "sha256";

    public void Invalidate(string relativePath)
    {
        lock (_entries) _entries.Remove(relativePath);
    }

    public void Save()
    {
        lock (_entries)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(_cacheFile)!);
            File.WriteAllText(_cacheFile, JsonSerializer.Serialize(_entries));
        }
    }
}
