using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Windows;

namespace SwgLaunchpad.App;

public partial class App : Application
{
    private Mutex? _singleInstanceMutex;

    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr hWnd, int attribute, ref int value, int size);

    /// <summary>Dark title bar to match the theme. Older Windows versions ignore the calls.</summary>
    private static void DarkTitleBar(object sender, RoutedEventArgs e)
    {
        var handle = new System.Windows.Interop.WindowInteropHelper((Window)sender).Handle;
        int dark = 1, caption = 0x000E1012; // 0x00BBGGRR of BgBrush
        DwmSetWindowAttribute(handle, 20 /* DWMWA_USE_IMMERSIVE_DARK_MODE */, ref dark, sizeof(int));
        DwmSetWindowAttribute(handle, 35 /* DWMWA_CAPTION_COLOR, Windows 11 */, ref caption, sizeof(int));
    }

    protected override void OnStartup(StartupEventArgs e)
    {
        // One launcher at a time: two instances patching the same folders
        // would corrupt installs. (Multiple *game* clients are fine.)
        _singleInstanceMutex = new Mutex(true, @"Local\SwgUnifiedLaunchpad", out bool createdNew);
        if (!createdNew)
        {
            // Bring the existing window to the front instead of silently dying.
            // (Exclude ourselves — GetProcessesByName also matches this process.)
            var existing = Process.GetProcessesByName("SwgLaunchpad")
                .FirstOrDefault(p => p.Id != Environment.ProcessId && p.MainWindowHandle != IntPtr.Zero);
            if (existing is not null)
            {
                ShowWindow(existing.MainWindowHandle, 9 /* SW_RESTORE */);
                SetForegroundWindow(existing.MainWindowHandle);
            }
            Shutdown();
            return;
        }

        base.OnStartup(e);
        EventManager.RegisterClassHandler(typeof(Window), FrameworkElement.LoadedEvent, new RoutedEventHandler(DarkTitleBar));
        new MainWindow().Show();
    }

    protected override void OnExit(ExitEventArgs e)
    {
        _singleInstanceMutex?.Dispose();
        base.OnExit(e);
    }
}
