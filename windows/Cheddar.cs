// Cheddar.exe: starts Cheddar without a console, shows how far it is, and sits next to the clock until you quit.
// Everything else is in Python, which updates itself; so this should hardly ever have to change.
// It has to compile with the C# 5 compiler that is part of Windows.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

static class Program
{
    const string Name = "Local\\CheddarWindow";

    [STAThread]
    static int Main(string[] args)
    {
        bool first;
        using (Mutex only = new Mutex(true, Name, out first))
        using (EventWaitHandle show = new EventWaitHandle(false, EventResetMode.AutoReset, Name + "Show"))
        using (EventWaitHandle quit = new EventWaitHandle(false, EventResetMode.AutoReset, Name + "Quit"))
        {
            if (Array.IndexOf(args, "--quit") >= 0)     // the installer uses this
            {
                if (first) return 0;
                quit.Set();
                try { return only.WaitOne(40000) ? 0 : 1; }
                catch (AbandonedMutexException) { return 0; }
            }
            if (!first)
            {
                show.Set();
                return 0;
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new Cheddar(args, show, quit));
            only.ReleaseMutex();
            return 0;
        }
    }
}

class Cheddar : Form
{
    readonly List<string> words = new List<string>();
    readonly Queue<string> lines = new Queue<string>();
    readonly NotifyIcon tray = new NotifyIcon();
    readonly Label now = new Label();
    readonly ProgressBar bar = new ProgressBar();
    readonly TextBox all = new TextBox();
    readonly Button again = new Button(), copy = new Button();
    readonly System.Windows.Forms.Timer clock = new System.Windows.Forms.Timer();
    readonly EventWaitHandle show, quit;
    Process python;
    string address;
    bool opened, leaving;
    DateTime left;

    public Cheddar(string[] args, EventWaitHandle show, EventWaitHandle quit)
    {
        this.show = show;
        this.quit = quit;
        foreach (string a in args)
        {
            if (a == "--tray") opened = true;   // started with Windows: no window and no browser
            else words.Add(a);
        }

        Text = "Cheddar";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Font = SystemFonts.MessageBoxFont;
        AutoScaleMode = AutoScaleMode.Font;
        ClientSize = new Size(560, 330);
        MinimumSize = new Size(420, 260);
        StartPosition = FormStartPosition.CenterScreen;
        TableLayoutPanel table = new TableLayoutPanel();
        table.Dock = DockStyle.Fill;
        table.Padding = new Padding(14);
        table.ColumnCount = 1;
        now.AutoSize = true;
        now.MaximumSize = new Size(530, 0);
        now.Margin = new Padding(3, 0, 3, 10);
        bar.Style = ProgressBarStyle.Marquee;
        bar.Dock = DockStyle.Top;
        bar.Height = 14;
        all.Multiline = all.ReadOnly = true;
        all.ScrollBars = ScrollBars.Vertical;
        all.Dock = DockStyle.Fill;
        all.BackColor = SystemColors.Window;
        all.Margin = new Padding(3, 12, 3, 8);
        all.AccessibleName = "What Cheddar says";
        FlowLayoutPanel row = new FlowLayoutPanel();
        row.AutoSize = true;
        row.Dock = DockStyle.Fill;
        row.FlowDirection = FlowDirection.RightToLeft;
        again.Text = "Start again";
        copy.Text = "Copy this text";
        again.AutoSize = copy.AutoSize = true;
        again.Visible = false;
        again.Click += delegate { Start(); };
        copy.Click += delegate { if (all.Text.Length > 0) Clipboard.SetText(all.Text); };
        row.Controls.Add(again);
        row.Controls.Add(copy);
        table.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        table.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        table.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        table.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        table.Controls.Add(now);
        table.Controls.Add(bar);
        table.Controls.Add(all);
        table.Controls.Add(row);
        Controls.Add(table);

        ContextMenuStrip menu = new ContextMenuStrip();
        menu.Items.Add("Open Cheddar", null, delegate { OpenPage(""); });
        menu.Items.Add("Updates", null, delegate { OpenPage("settings#update"); });
        menu.Items.Add("What Cheddar says", null, delegate { Bring(); });
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("Quit", null, delegate { Stop(); });
        menu.Items[0].Font = new Font(menu.Font, FontStyle.Bold);
        tray.Icon = Icon;
        tray.Text = "Cheddar";
        tray.ContextMenuStrip = menu;
        tray.DoubleClick += delegate { OpenPage(""); };
        tray.Visible = true;

        clock.Interval = 200;
        clock.Tick += Tick;
        clock.Start();
        IntPtr made = Handle;   // so that things can be shown even if the window never was
        Start();
        if (!opened) Bring();
    }

    protected override void SetVisibleCore(bool visible)
    {
        base.SetVisibleCore(visible && wanted);
    }
    bool wanted;

    void Bring()
    {
        wanted = true;
        Show();
        if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
        Activate();
    }

    void Start()
    {
        again.Visible = false;
        bar.Visible = true;
        address = null;
        now.Text = "Starting. The first time I download about 1.3 GB, which can take a while. You can close this window: I'll stay next to the clock.";
        string folder = Path.GetDirectoryName(Application.ExecutablePath);
        ProcessStartInfo info = new ProcessStartInfo(Path.Combine(folder, "python\\python.exe"));
        StringBuilder line = new StringBuilder("-P -m cheddar");
        foreach (string word in words) line.Append(" \"").Append(word.Replace("\"", "")).Append('"');
        info.Arguments = line.ToString();
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        info.RedirectStandardInput = info.RedirectStandardOutput = info.RedirectStandardError = true;
        info.StandardOutputEncoding = info.StandardErrorEncoding = new UTF8Encoding(false);
        info.WorkingDirectory = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        // Another Python on this computer must not get mixed up with this one.
        foreach (string name in new[] { "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONUSERBASE", "PIP_TARGET", "PIP_PREFIX", "PIP_USER", "CHEDDAR_KEPT" })
            info.EnvironmentVariables.Remove(name);
        info.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
        info.EnvironmentVariables["PYTHONUTF8"] = "1";
        info.EnvironmentVariables["CHEDDAR_WINDOW"] = "1";
        info.EnvironmentVariables["CHEDDAR_EXE"] = Application.ExecutablePath;
        try
        {
            python = new Process();
            python.StartInfo = info;
            DataReceivedEventHandler hear = delegate(object o, DataReceivedEventArgs e) { if (e.Data != null) lock (lines) lines.Enqueue(e.Data); };
            python.OutputDataReceived += hear;
            python.ErrorDataReceived += hear;
            python.Start();
            python.BeginOutputReadLine();
            python.BeginErrorReadLine();
        }
        catch (Exception error)
        {
            python = null;
            Trouble("I couldn't start: " + error.Message + " Installing Cheddar again should repair this.");
        }
    }

    void Tick(object sender, EventArgs e)
    {
        Listen();
        if (show.WaitOne(0)) { if (address != null) OpenPage(""); else Bring(); }
        if (quit.WaitOne(0)) Stop();
        if (python == null) { if (leaving) Finish(); return; }
        if (python.HasExited)
        {
            python.WaitForExit();   // until the last line has arrived
            Listen();
            int code = python.ExitCode;
            python.Dispose();
            python = null;
            if (leaving || code == 0) Finish();
            else Trouble("I stopped. What went wrong is probably in the last lines below.");
        }
        else if (leaving && (DateTime.Now - left).TotalSeconds > 30)
        {
            ProcessStartInfo kill = new ProcessStartInfo("taskkill", "/T /F /PID " + python.Id);
            kill.UseShellExecute = false;
            kill.CreateNoWindow = true;
            Process.Start(kill).WaitForExit();
            left = DateTime.Now;
        }
    }

    void Listen()
    {
        for (; ; )
        {
            string line;
            lock (lines) { if (lines.Count == 0) return; line = lines.Dequeue(); }
            if (line.Trim().Length == 0) continue;
            // Only kept here, never in a file: it can be what was said in the room.
            if (all.TextLength > 60000) all.Text = all.Text.Substring(30000);
            all.AppendText(line + Environment.NewLine);
            Match found = Regex.Match(line, "^Open (http://\\S+) to see");
            if (found.Success)
            {
                address = found.Groups[1].Value;
                bar.Visible = false;
                now.Text = "I'm running. You find me next to the clock; my page is in your browser.";
                if (!opened) { opened = true; Hide(); OpenPage(""); }
            }
            else if (address == null && !leaving && !line.StartsWith("(")) now.Text = line;
            if (line.StartsWith("Installing version") || line.StartsWith("Setting up the graphics card"))
            {
                address = null;
                bar.Visible = true;
                now.Text = line;
            }
        }
    }

    void Trouble(string text)
    {
        address = null;
        bar.Visible = false;
        again.Visible = true;
        now.Text = text;
        Bring();
    }

    void OpenPage(string where)
    {
        if (address == null) { Bring(); return; }
        try { Process.Start(address + (address.Contains("?") ? "" : where)); }
        catch (Exception) { MessageBox.Show("Open " + address + " in your browser.", "Cheddar"); }
    }

    void Stop()
    {
        if (leaving) return;
        leaving = true;
        left = DateTime.Now;
        now.Text = "Stopping.";
        if (python == null) return;
        try { python.StandardInput.Close(); }   // it stops when this closes
        catch (Exception) { }
    }

    void Finish()
    {
        clock.Stop();
        tray.Visible = false;
        tray.Dispose();
        Application.Exit();
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (e.CloseReason == CloseReason.UserClosing)
        {
            e.Cancel = true;
            if (python == null) Finish();
            else Hide();
        }
        base.OnFormClosing(e);
    }
}
