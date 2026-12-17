using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using SwgLaunchpad.Core.Models;

namespace SwgLaunchpad.App;

/// <summary>
/// Per-server manifest editor. Saving produces a local override manifest
/// (validated with the same rules as a fetched one); it never modifies the
/// server's published manifest or the registry.
/// </summary>
public partial class EditServerWindow : Window
{
    private readonly ServerManifest _original;

    /// <summary>Set when the user saved a valid edited manifest.</summary>
    public ServerManifest? EditedManifest { get; private set; }

    /// <summary>Set when the user asked to remove their local edits.</summary>
    public bool ResetRequested { get; private set; }

    public EditServerWindow(ServerManifest manifest, bool hasOverride)
    {
        InitializeComponent();
        _original = manifest;

        HeaderText.Text = $"Edit {manifest.Name}";
        ServerIdBox.Text = manifest.ServerId;
        NameBox.Text = manifest.Name;
        EraBox.Text = manifest.Era;
        DescriptionBox.Text = manifest.Description;
        WebsiteBox.Text = manifest.Website ?? "";
        DiscordBox.Text = manifest.Discord ?? "";
        LoginHostBox.Text = manifest.Login.Host;
        LoginPortBox.Text = manifest.Login.Port.ToString();
        ExecutableBox.Text = manifest.Client.Executable;
        ArgumentsBox.Text = manifest.Client.Arguments;
        MultiInstanceBox.IsChecked = manifest.Client.AllowMultiInstance;
        BaseUrlBox.Text = manifest.Files.BaseUrl;
        FileManifestUrlBox.Text = manifest.Files.FileManifestUrl;
        NewsUrlBox.Text = manifest.NewsUrl ?? "";
        StatusUrlBox.Text = manifest.StatusUrl ?? "";

        foreach (ComboBoxItem item in FormatBox.Items)
            if ((string)item.Content == manifest.Files.Format) FormatBox.SelectedItem = item;
        if (FormatBox.SelectedItem is null) FormatBox.SelectedIndex = 0;

        if (hasOverride) ResetButton.Visibility = Visibility.Visible;
    }

    private void OnSave(object sender, RoutedEventArgs e)
    {
        if (!int.TryParse(LoginPortBox.Text.Trim(), out var port))
        {
            ShowError("Login port must be a number (1–65535).");
            return;
        }

        // Deep-copy the original, then apply the edits — unknown/auth fields carry over untouched.
        var edited = JsonSerializer.Deserialize<ServerManifest>(JsonSerializer.Serialize(_original))!;
        edited.Name = NameBox.Text.Trim();
        edited.Era = EraBox.Text.Trim();
        edited.Description = DescriptionBox.Text.Trim();
        edited.Website = NullIfBlank(WebsiteBox.Text);
        edited.Discord = NullIfBlank(DiscordBox.Text);
        edited.Login.Host = LoginHostBox.Text.Trim();
        edited.Login.Port = port;
        edited.Client.Executable = ExecutableBox.Text.Trim();
        edited.Client.Arguments = ArgumentsBox.Text.Trim();
        edited.Client.AllowMultiInstance = MultiInstanceBox.IsChecked == true;
        edited.Files.BaseUrl = BaseUrlBox.Text.Trim();
        edited.Files.FileManifestUrl = FileManifestUrlBox.Text.Trim();
        edited.Files.Format = (string)((ComboBoxItem)FormatBox.SelectedItem).Content;
        edited.NewsUrl = NullIfBlank(NewsUrlBox.Text);
        edited.StatusUrl = NullIfBlank(StatusUrlBox.Text);

        try
        {
            edited.Validate();
        }
        catch (InvalidDataException ex)
        {
            ShowError(ex.Message);
            return;
        }

        EditedManifest = edited;
        DialogResult = true;
    }

    private void OnReset(object sender, RoutedEventArgs e)
    {
        if (MessageBox.Show(this, "Remove your local edits and use the published manifest again?",
                "Reset to published", MessageBoxButton.YesNo, MessageBoxImage.Question) != MessageBoxResult.Yes)
            return;
        ResetRequested = true;
        DialogResult = true;
    }

    private void OnCancel(object sender, RoutedEventArgs e) => DialogResult = false;

    private void ShowError(string message)
    {
        ErrorText.Text = message;
        ErrorText.Visibility = Visibility.Visible;
    }

    private static string? NullIfBlank(string s) =>
        string.IsNullOrWhiteSpace(s) ? null : s.Trim();
}
