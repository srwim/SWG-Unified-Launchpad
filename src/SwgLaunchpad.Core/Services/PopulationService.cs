using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using System.Xml.Linq;
using SwgLaunchpad.Core.Models;

namespace SwgLaunchpad.Core.Services;

/// <summary>
/// One status reading. Accounts and characters are different units (one account
/// can have several characters online), so they are never converted.
/// Online is a count whose unit the server doesn't state.
/// </summary>
public sealed record Population(int? Accounts, int? Characters, int? Online)
{
    /// <summary>The one number to use when only one fits: accounts if known.</summary>
    public int? Headline => Accounts ?? Characters ?? Online;

    /// <summary>Card text; always names the unit when the server states it.</summary>
    public override string ToString() => this switch
    {
        { Accounts: int a, Characters: int c } => $"{Unit(a, "account")} online ({Unit(c, "character")})",
        { Accounts: int a } => $"{Unit(a, "account")} online",
        { Characters: int c } => $"{Unit(c, "character")} online",
        { Online: int n } => $"{n:N0} online",
        _ => "",
    };

    private static string Unit(int n, string word) => $"{n:N0} {word}{(n == 1 ? "" : "s")}";
}

/// <summary>
/// Reads a server's player count from its optional statusUrl. Understands the
/// two formats in the wild: SWGEmu-style status XML and simple JSON.
///
///   XML:  &lt;zoneServer&gt;...&lt;users connected="142"/&gt;...&lt;/zoneServer&gt;
///         (any element named "users" with a "connected" attribute, or an
///          element/attribute named "online"/"population")
///   JSON: { "accounts": 186, "characters": 440 }, or a count with no stated
///         unit: { "online": 142 }, { "population": 142 }, { "users": 142 }
///
/// statusUrl may also be "host:port": an SWGEmu (Core3) status server, which
/// writes its status XML to any TCP client and hangs up. It counts characters.
///
/// Rules match tools/population_push.py, which feeds the r/swg table.
/// </summary>
public sealed class PopulationService
{
    private readonly HttpClient _http;

    public PopulationService(HttpClient? http = null)
    {
        _http = http ?? new HttpClient { Timeout = TimeSpan.FromSeconds(8) };
        _http.DefaultRequestHeaders.UserAgent.ParseAdd("SwgLaunchpad/1.0");
    }

    /// <summary>Just the headline number; see <see cref="GetAsync"/> for the unit.</summary>
    public async Task<int?> GetPopulationAsync(string? statusUrl, CancellationToken ct = default) =>
        (await GetAsync(statusUrl, ct))?.Headline;

    public async Task<Population?> GetAsync(string? statusUrl, CancellationToken ct = default)
    {
        if (string.IsNullOrWhiteSpace(statusUrl)) return null;
        try
        {
            return Parse(ServerManifest.TryParseStatusHostPort(statusUrl, out var host, out var port)
                ? await ReadStatusPortAsync(host, port, ct)
                : await _http.GetStringAsync(statusUrl, ct));
        }
        catch
        {
            return null;
        }
    }

    /// <summary>Null when there is no usable count.</summary>
    public static Population? Parse(string body)
    {
        body = body.TrimStart();
        var p = body.StartsWith('{') || body.StartsWith('[') ? ParseJson(body) : ParseXml(body);
        if (p?.Headline is null) return null;
        // More accounts than characters means registration totals, not who is online.
        return p.Accounts > (p.Characters ?? p.Online) ? null : p;
    }

    private static async Task<string> ReadStatusPortAsync(string host, int port, CancellationToken ct)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
        timeout.CancelAfter(TimeSpan.FromSeconds(8));
        using var tcp = new TcpClient();
        await tcp.ConnectAsync(host, port, timeout.Token);
        using var reader = new StreamReader(tcp.GetStream(), Encoding.Latin1); // Core3 sends ISO-8859-1
        var buffer = new char[16 * 1024];
        var text = new StringBuilder();
        int read;
        while (text.Length < 1 << 20 && (read = await reader.ReadAsync(buffer, timeout.Token)) > 0)
            text.Append(buffer, 0, read);
        return text.ToString();
    }

    private static Population? ParseXml(string xml)
    {
        try
        {
            var doc = XDocument.Parse(xml);
            foreach (var el in doc.Descendants())
            {
                var name = el.Name.LocalName.ToLowerInvariant();
                if (name is "users" or "online" or "population" or "connected")
                {
                    var text = el.Attribute("connected")?.Value ?? el.Attribute("count")?.Value
                        // Only leaf text: SWGEmu's <users> wraps <connected>/<cap>/<max>.
                        ?? (el.HasElements ? "" : el.Value);
                    if (!int.TryParse(text.Trim(), out var n) || n < 0) continue;
                    // Core3's <connected> is one per logged-in character, AFK included.
                    return doc.Root!.Name.LocalName.Equals("zoneServer", StringComparison.OrdinalIgnoreCase)
                        ? new Population(null, n, null)
                        : new Population(null, null, n);
                }
            }
        }
        catch { /* not parseable */ }
        return null;
    }

    private static Population? ParseJson(string json)
    {
        try
        {
            using var doc = JsonDocument.Parse(json);
            var root = doc.RootElement;
            // Top level only: a nested "accounts" is as likely to be a registration total.
            int? Top(string key) => root.ValueKind == JsonValueKind.Object
                && root.TryGetProperty(key, out var prop) ? AsCount(prop) : null;
            return new Population(Top("accounts"), Top("characters"), FindPopulation(root));
        }
        catch { /* not parseable */ }
        return null;
    }

    /// <summary>
    /// Depth-first search for the first population-like value anywhere in the
    /// document. Real status endpoints nest it (e.g. SWG Legends'
    /// stats.Omega.most_recent.population), so a top-level-only scan misses it.
    /// "highest_population" is intentionally not matched — we want the current count.
    /// </summary>
    private static int? FindPopulation(JsonElement el)
    {
        switch (el.ValueKind)
        {
            case JsonValueKind.Object:
                foreach (var key in new[] { "online", "population", "users", "connected" })
                    if (el.TryGetProperty(key, out var prop) && AsCount(prop) is int direct)
                        return direct;
                foreach (var child in el.EnumerateObject())
                    if (FindPopulation(child.Value) is int nested) return nested;
                return null;
            case JsonValueKind.Array:
                foreach (var item in el.EnumerateArray())
                    if (FindPopulation(item) is int nested) return nested;
                return null;
            default:
                return null;
        }
    }

    private static int? AsCount(JsonElement prop)
    {
        if (prop.ValueKind == JsonValueKind.Number && prop.TryGetInt32(out var n) && n >= 0) return n;
        if (prop.ValueKind == JsonValueKind.String && int.TryParse(prop.GetString(), out var s) && s >= 0) return s;
        return null;
    }
}
