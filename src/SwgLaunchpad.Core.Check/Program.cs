// Population parsing checks. Run: dotnet run --project src/SwgLaunchpad.Core.Check
// Keep the cases in step with tools/test_population_push.py.
using System.Globalization;
using SwgLaunchpad.Core.Services;

CultureInfo.CurrentCulture = CultureInfo.InvariantCulture;
const string core3 = "<?xml version=\"1.0\"?><zoneServer><name>B</name><users><connected>12</connected>"
    + "<cap>3000</cap><max>45</max><total>9999</total></users></zoneServer>";

(string Body, string? Expected)[] cases =
[
    ("""{"online": 1440, "accounts": 1186, "characters": 1440}""", "1,186 accounts online (1,440 characters)"),
    ("""{"accounts": 1, "characters": 1}""", "1 account online (1 character)"),
    ("""{"accounts": 0, "characters": 0}""", "0 accounts online (0 characters)"),
    ("""{"accounts": 372}""", "372 accounts online"),
    ("""{"online": 520}""", "520 online"),
    ("""{"online": 9, "totals": {"accounts": 50000}}""", "9 online"),
    ("""{"stats": {"Omega": {"most_recent": {"population": "88"}, "highest_population": 512}}}""", "88 online"),
    (core3, "12 characters online"),
    ("""<zone><users connected="142"/></zone>""", "142 online"),
    // Unusable: registration totals, negatives, wrong types, not a status document.
    ("""{"accounts": 50000, "characters": 440}""", null),
    ("""{"accounts": 50000, "online": 440}""", null),
    ("""{"online": -5}""", null),
    ("""{"accounts": true, "characters": -1}""", null),
    ("""{"online": """, null),
    ("[]", null),
    ("<html><body>502</body>", null),
    ("", null),
];

var failed = 0;
foreach (var (body, expected) in cases)
{
    var actual = PopulationService.Parse(body)?.ToString();
    if (actual == expected) continue;
    failed++;
    Console.Error.WriteLine($"FAIL {body}\n  expected: {expected ?? "null"}\n  actual:   {actual ?? "null"}");
}
Console.WriteLine($"{cases.Length - failed}/{cases.Length} passed");
return failed == 0 ? 0 : 1;
