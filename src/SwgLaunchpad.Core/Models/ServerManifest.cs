using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

namespace SwgLaunchpad.Core.Models;

/// <summary>
/// The manifest each server hosts at a stable HTTPS URL. This is the server's
/// "submission": everything the launcher needs to patch, configure, and launch
/// that server's client.
/// </summary>
public sealed class ServerManifest
{
    [JsonPropertyName("manifestVersion")] public int ManifestVersion { get; set; } = 1;
    [JsonPropertyName("serverId")] public string ServerId { get; set; } = "";
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("description")] public string Description { get; set; } = "";
    [JsonPropertyName("era")] public string Era { get; set; } = "";
    /// <summary>Server engine: "Core3" (SWGEmu), "Source" (original SOE source), "Holocore", or "Other".</summary>
    [JsonPropertyName("engine")] public string? Engine { get; set; }
    [JsonPropertyName("website")] public string? Website { get; set; }
    [JsonPropertyName("discord")] public string? Discord { get; set; }
    [JsonPropertyName("bannerUrl")] public string? BannerUrl { get; set; }
    [JsonPropertyName("newsUrl")] public string? NewsUrl { get; set; }
    /// <summary>
    /// Optional player-count source: an http(s) URL returning SWGEmu status XML
    /// or JSON, or "host:port" for an SWGEmu (Core3) status server.
    /// </summary>
    [JsonPropertyName("statusUrl")] public string? StatusUrl { get; set; }
    [JsonPropertyName("login")] public LoginInfo Login { get; set; } = new();
    [JsonPropertyName("client")] public ClientInfo Client { get; set; } = new();
    [JsonPropertyName("files")] public FilesInfo Files { get; set; } = new();
    [JsonPropertyName("auth")] public AuthInfo Auth { get; set; } = new();

    private static readonly Regex ServerIdPattern = new("^[a-z0-9][a-z0-9-]{1,63}$", RegexOptions.Compiled);
    private static readonly Regex HostPortPattern = new(@"^([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+):(\d{1,5})$", RegexOptions.Compiled);

    /// <summary>True when statusUrl is "host:port" (an SWGEmu status server) rather than a URL.</summary>
    public static bool TryParseStatusHostPort(string? statusUrl, out string host, out int port)
    {
        var m = HostPortPattern.Match(statusUrl?.Trim() ?? "");
        host = m.Success ? m.Groups[1].Value : "";
        port = m.Success && int.TryParse(m.Groups[2].Value, out var p) && p is > 0 and < 65536 ? p : 0;
        return port != 0;
    }

    /// <summary>Throws if the manifest is structurally invalid or unsafe.</summary>
    public void Validate()
    {
        if (ManifestVersion != 1)
            throw new InvalidDataException($"Unsupported manifestVersion {ManifestVersion}.");
        if (!ServerIdPattern.IsMatch(ServerId))
            throw new InvalidDataException($"Invalid serverId '{ServerId}' (lowercase letters, digits, hyphens; 2-64 chars).");
        if (string.IsNullOrWhiteSpace(Name))
            throw new InvalidDataException("Manifest is missing a server name.");
        if (string.IsNullOrWhiteSpace(Login.Host) || Login.Port is < 1 or > 65535)
            throw new InvalidDataException("Manifest login host/port is missing or invalid.");
        if (string.IsNullOrWhiteSpace(Client.Executable) ||
            Client.Executable.IndexOfAny(new[] { '/', '\\' }) >= 0)
            throw new InvalidDataException("client.executable must be a bare file name.");
        // http is tolerated for patch data (several real patch servers are
        // http-only) because every downloaded byte is hash-verified anyway.
        RequireWebUrl(Files.BaseUrl, "files.baseUrl");
        RequireWebUrl(Files.FileManifestUrl, "files.fileManifestUrl");
        if (!Files.BaseUrl.EndsWith('/'))
            throw new InvalidDataException("files.baseUrl must end with '/'.");
        if (!FileManifestFormats.IsKnown(Files.Format))
            throw new InvalidDataException($"Unknown files.format '{Files.Format}' (use launchpad, required2, or roc).");
        foreach (var extra in Files.ExtraManifestUrls)
            RequireWebUrl(extra, "files.extraManifestUrls");

        // Optional URLs are opened via the shell or fetched — never allow
        // anything but web URLs (a hostile manifest must not be able to point
        // "Website" at a local executable).
        RequireWebUrlIfPresent(Website, "website");
        RequireWebUrlIfPresent(Discord, "discord");
        RequireWebUrlIfPresent(BannerUrl, "bannerUrl");
        RequireWebUrlIfPresent(NewsUrl, "newsUrl");
        if (!TryParseStatusHostPort(StatusUrl, out _, out _))
            RequireWebUrlIfPresent(StatusUrl, "statusUrl");
        RequireWebUrlIfPresent(Auth.RegisterUrl, "auth.registerUrl");
        RequireWebUrlIfPresent(Auth.PasswordResetUrl, "auth.passwordResetUrl");
        if (!string.IsNullOrWhiteSpace(Auth.LoginUrl))
            RequireHttps(Auth.LoginUrl, "auth.loginUrl"); // credentials are POSTed here
    }

    private static void RequireHttps(string? url, string field)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri) || uri.Scheme != Uri.UriSchemeHttps)
            throw new InvalidDataException($"{field} must be an absolute https:// URL.");
    }

    private static void RequireWebUrl(string? url, string field)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri) ||
            (uri.Scheme != Uri.UriSchemeHttps && uri.Scheme != Uri.UriSchemeHttp))
            throw new InvalidDataException($"{field} must be an absolute http(s) URL.");
    }

    private static void RequireWebUrlIfPresent(string? url, string field)
    {
        if (string.IsNullOrWhiteSpace(url)) return;
        RequireWebUrl(url, field);
    }
}

public sealed class LoginInfo
{
    [JsonPropertyName("host")] public string Host { get; set; } = "";
    [JsonPropertyName("port")] public int Port { get; set; }
}

public sealed class ClientInfo
{
    [JsonPropertyName("executable")] public string Executable { get; set; } = "SWGEmu.exe";
    [JsonPropertyName("arguments")] public string Arguments { get; set; } = "";
    [JsonPropertyName("allowMultiInstance")] public bool AllowMultiInstance { get; set; } = true;
}

public sealed class FilesInfo
{
    [JsonPropertyName("baseUrl")] public string BaseUrl { get; set; } = "";
    [JsonPropertyName("fileManifestUrl")] public string FileManifestUrl { get; set; } = "";

    /// <summary>File-manifest format: "launchpad" (default), "required2", or "roc". See FileManifestFormats.</summary>
    [JsonPropertyName("format")] public string Format { get; set; } = FileManifestFormats.Launchpad;

    /// <summary>
    /// Additional file manifests (same format) unioned beneath the primary —
    /// the primary wins on path collisions. Lets a server compose "engine base
    /// client + my files" the way the existing launcher ecosystem does.
    /// </summary>
    [JsonPropertyName("extraManifestUrls")] public List<string> ExtraManifestUrls { get; set; } = new();
}

/// <summary>
/// How the server handles accounts. mode "none": accounts are entered at the
/// in-game login screen (SWGEmu style) — the launcher stays out of it.
/// mode "launcher": the launcher collects credentials (SWG Legends style),
/// stores them DPAPI-encrypted, optionally validates them against loginUrl
/// (POST {username,password}, 2xx = valid), and substitutes {username} and
/// {password} placeholders in client.arguments at launch.
/// </summary>
public sealed class AuthInfo
{
    [JsonPropertyName("mode")] public string Mode { get; set; } = "none";
    [JsonPropertyName("registerUrl")] public string? RegisterUrl { get; set; }
    [JsonPropertyName("passwordResetUrl")] public string? PasswordResetUrl { get; set; }
    [JsonPropertyName("loginUrl")] public string? LoginUrl { get; set; }

    [JsonIgnore] public bool RequiresLauncherLogin =>
        string.Equals(Mode, "launcher", StringComparison.OrdinalIgnoreCase);
}
