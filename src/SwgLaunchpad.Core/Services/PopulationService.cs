using System.Text.Json;
using System.Xml.Linq;

namespace SwgLaunchpad.Core.Services;

/// <summary>
/// Reads a server's player count from its optional statusUrl. Understands the
/// two formats in the wild: SWGEmu-style status XML and simple JSON.
///
///   XML:  &lt;zoneServer&gt;...&lt;users connected="142"/&gt;...&lt;/zoneServer&gt;
///         (any element named "users" with a "connected" attribute, or an
///          element/attribute named "online"/"population")
///   JSON: { "online": 142 }  or  { "population": 142 }  or  { "users": 142 }
/// </summary>
public sealed class PopulationService
{
    private readonly HttpClient _http;

    public PopulationService(HttpClient? http = null)
    {
        _http = http ?? new HttpClient { Timeout = TimeSpan.FromSeconds(8) };
        _http.DefaultRequestHeaders.UserAgent.ParseAdd("SwgLaunchpad/1.0");
    }

    public async Task<int?> GetPopulationAsync(string? statusUrl, CancellationToken ct = default)
    {
        if (string.IsNullOrWhiteSpace(statusUrl)) return null;
        try
        {
            var body = (await _http.GetStringAsync(statusUrl, ct)).TrimStart();
            return body.StartsWith('{') || body.StartsWith('[')
                ? ParseJson(body)
                : ParseXml(body);
        }
        catch
        {
            return null;
        }
    }

    private static int? ParseXml(string xml)
    {
        try
        {
            var doc = XDocument.Parse(xml);
            foreach (var el in doc.Descendants())
            {
                var name = el.Name.LocalName.ToLowerInvariant();
                if (name is "users" or "online" or "population" or "connected")
                {
                    var attr = el.Attribute("connected")?.Value ?? el.Attribute("count")?.Value;
                    var text = attr ?? el.Value;
                    if (int.TryParse(text.Trim(), out var n) && n >= 0) return n;
                }
            }
        }
        catch { /* not parseable */ }
        return null;
    }

    private static int? ParseJson(string json)
    {
        try
        {
            using var doc = JsonDocument.Parse(json);
            return FindPopulation(doc.RootElement);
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
