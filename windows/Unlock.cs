// CheddarUnlock.exe: opens the lock screen of this computer when Cheddar is asked to.
//
// An ordinary program can neither see nor touch the lock screen. A Windows service can, which is why this is one, and why setting it up
// asks for an administrator. The password is typed into this program's own window, never into a web page, and Cheddar never sees it.
//
//   setup SID     asks for the password or PIN of this person, keeps it and installs the service
//   remove        takes all of it away again
//   service       what Windows starts. It listens on a pipe that only this person can open, and does one thing: "unlock"
//   type          started by the service on the screen in front, and types
//
// The password is encrypted with the key of this computer, in a part of the registry that only Windows itself and administrators can read.
// After two attempts that Windows refused it isn't tried again until it is typed in anew, so that the account never gets locked out.
using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Pipes;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.ServiceProcess;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("Cheddar unlock")]
[assembly: AssemblyProduct("Cheddar")]

static class Unlock
{
    const string Name = "CheddarUnlock", Pipe = "cheddar-unlock", Key = @"SOFTWARE\Cheddar Unlock";
    const int Refusals = 2;
    static readonly byte[] Salt = Encoding.UTF8.GetBytes("cheddar unlock");
    static readonly SecurityIdentifier Windows = new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null);
    static readonly SecurityIdentifier Administrators = new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null);

    static string Folder { get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Cheddar Unlock"); } }
    static string Installed { get { return Path.Combine(Folder, "CheddarUnlock.exe"); } }

    [STAThread]
    static int Main(string[] words)
    {
        string what = words.Length > 0 ? words[0] : "";
        try
        {
            if (what == "service") { ServiceBase.Run(new Service()); return 0; }
            if (what == "type") return Typing.Run(int.Parse(words[1]));
            if (what == "remove") { Remove(); return 0; }
            if (what == "setup" && words.Length > 1) return Setup(new SecurityIdentifier(words[1]), words.Length > 2 && words[2] == "--from-stdin");
            return 2;
        }
        catch (Exception problem)
        {
            if (what == "setup" && words.Length < 3)
                MessageBox.Show("That didn't work: " + problem.Message, "Cheddar", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            else
                Console.Error.WriteLine(problem);
            return 1;
        }
    }

    // -- setting it up -------------------------------------------------------------------------------------------------------------

    static int Setup(SecurityIdentifier person, bool quietly)
    {
        string who = person.Translate(typeof(NTAccount)).Value, secret;
        bool pin;
        if (quietly)
        {
            string line = Console.In.ReadLine() ?? "";       // "pin 1234" or "password abc", for the check on GitHub's machines
            pin = line.StartsWith("pin ");
            secret = line.Substring(line.IndexOf(' ') + 1);
        }
        else
        {
            Application.EnableVisualStyles();
            using (Question question = new Question(who))
            {
                if (question.ShowDialog() != DialogResult.OK) return 3;
                secret = question.Secret;
                pin = question.Pin;
            }
        }
        Stop();
        Directory.CreateDirectory(Folder);
        File.Copy(Assembly.GetExecutingAssembly().Location, Installed, true);
        Keep(person, secret, pin);
        IntPtr manager = Native.OpenSCManager(null, null, 0xF003F);
        if (manager == IntPtr.Zero) throw new Win32Exception();
        try
        {
            IntPtr service = Native.OpenService(manager, Name, 0xF01FF);
            if (service == IntPtr.Zero)
                service = Native.CreateService(manager, Name, "Cheddar unlock", 0xF01FF, 0x10, 2, 1, "\"" + Installed + "\" service", null, IntPtr.Zero, null, null, null);
            if (service == IntPtr.Zero) throw new Win32Exception();
            Native.CloseServiceHandle(service);
        }
        finally { Native.CloseServiceHandle(manager); }
        using (ServiceController service = new ServiceController(Name))
        {
            service.Start();
            service.WaitForStatus(ServiceControllerStatus.Running, TimeSpan.FromSeconds(20));
        }
        if (!quietly) MessageBox.Show("Cheddar can unlock this computer now.", "Cheddar", MessageBoxButtons.OK, MessageBoxIcon.Information);
        return 0;
    }

    static void Stop()
    {
        foreach (ServiceController service in ServiceController.GetServices())
            using (service)
                if (service.ServiceName == Name && service.Status != ServiceControllerStatus.Stopped)
                {
                    service.Stop();
                    service.WaitForStatus(ServiceControllerStatus.Stopped, TimeSpan.FromSeconds(20));
                }
        for (int i = 0; i < 40 && Process.GetProcessesByName(Name).Length > 1; i++) Thread.Sleep(100);      // this one is one of them
    }

    static void Remove()
    {
        Stop();
        Registry.LocalMachine.DeleteSubKeyTree(Key, false);
        IntPtr manager = Native.OpenSCManager(null, null, 0xF003F), service = Native.OpenService(manager, Name, 0xF01FF);
        if (service != IntPtr.Zero)
        {
            Native.DeleteService(service);
            Native.CloseServiceHandle(service);
        }
        Native.CloseServiceHandle(manager);
        if (Directory.Exists(Folder)) Directory.Delete(Folder, true);
    }

    static void Keep(SecurityIdentifier person, string secret, bool pin)
    {
        RegistrySecurity only = new RegistrySecurity();
        only.SetAccessRuleProtection(true, false);
        foreach (SecurityIdentifier who in new[] { Windows, Administrators })
            only.AddAccessRule(new RegistryAccessRule(who, RegistryRights.FullControl, InheritanceFlags.ContainerInherit, PropagationFlags.None, AccessControlType.Allow));
        Registry.LocalMachine.DeleteSubKeyTree(Key, false);
        using (RegistryKey key = Registry.LocalMachine.CreateSubKey(Key, RegistryKeyPermissionCheck.ReadWriteSubTree, only))
        {
            key.SetValue("Person", person.Value);
            key.SetValue("Pin", pin ? 1 : 0);
            key.SetValue("Refused", 0);
            key.SetValue("Secret", ProtectedData.Protect(Encoding.UTF8.GetBytes(secret), Salt, DataProtectionScope.LocalMachine));
        }
    }

    /// The window in which the password is typed.
    class Question : Form
    {
        readonly TextBox box = new TextBox(), again = new TextBox();
        readonly RadioButton password = new RadioButton(), number = new RadioButton();
        readonly string who;

        public string Secret { get { return box.Text; } }
        public bool Pin { get { return number.Checked; } }

        public Question(string person)
        {
            who = person;
            Text = "Cheddar";
            Font = SystemFonts.MessageBoxFont;
            AutoScaleMode = AutoScaleMode.Font;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = MinimizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            TopMost = true;
            AutoSize = true;
            AutoSizeMode = AutoSizeMode.GrowAndShrink;
            FlowLayoutPanel rows = new FlowLayoutPanel { FlowDirection = FlowDirection.TopDown, AutoSize = true, WrapContents = false, Padding = new Padding(16) };
            rows.Controls.Add(Words("Let Cheddar unlock this computer for " + who + "."));
            rows.Controls.Add(Words("What does your lock screen ask for?"));
            password.Text = "My password";
            number.Text = "My PIN";
            password.AutoSize = number.AutoSize = password.Checked = true;
            rows.Controls.Add(password);
            rows.Controls.Add(number);
            box.UseSystemPasswordChar = again.UseSystemPasswordChar = true;
            box.Width = again.Width = 320;
            box.MaxLength = again.MaxLength = 127;
            rows.Controls.Add(Words("Type or paste it here:"));
            rows.Controls.Add(box);
            rows.Controls.Add(Words("And once more:"));
            rows.Controls.Add(again);
            rows.Controls.Add(Words("It stays on this computer, encrypted, and only Windows and an administrator can read it. Whoever can open Cheddar's page on your phone can then unlock this computer."));
            Button yes = new Button { Text = "Save", AutoSize = true }, no = new Button { Text = "Cancel", AutoSize = true, DialogResult = DialogResult.Cancel };
            yes.Click += Check;
            FlowLayoutPanel buttons = new FlowLayoutPanel { AutoSize = true };
            buttons.Controls.Add(yes);
            buttons.Controls.Add(no);
            rows.Controls.Add(buttons);
            Controls.Add(rows);
            AcceptButton = yes;
            CancelButton = no;
            Shown += delegate { Activate(); box.Focus(); };
        }

        static Label Words(string words)
        {
            return new Label { Text = words, AutoSize = true, MaximumSize = new Size(380, 0), Margin = new Padding(3, 8, 3, 3) };
        }

        void Check(object sender, EventArgs e)
        {
            string wrong = box.Text == "" ? "The box is empty." : box.Text != again.Text ? "The two aren't the same." : null;
            if (wrong == null && !Pin && !Accepted(who, box.Text)
                && MessageBox.Show(this, "Windows doesn't take this password. If you sign in with a PIN, choose \"My PIN\" instead. Save it all the same?", "Cheddar",
                                   MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2) != DialogResult.Yes) return;
            if (wrong != null) MessageBox.Show(this, wrong, "Cheddar", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            else DialogResult = DialogResult.OK;
        }

        static bool Accepted(string who, string secret)
        {
            string[] parts = who.Split('\\');
            IntPtr token;
            if (!Native.LogonUser(parts[parts.Length - 1], parts.Length > 1 ? parts[0] : ".", secret, 2, 0, out token)) return false;
            Native.CloseHandle(token);
            return true;
        }
    }

    // -- the service ---------------------------------------------------------------------------------------------------------------

    class Service : ServiceBase
    {
        volatile bool over;

        public Service() { ServiceName = Name; CanShutdown = true; }

        protected override void OnStart(string[] words)
        {
            Thread ears = new Thread(Listen) { IsBackground = true };
            ears.Start();
        }

        protected override void OnStop() { over = true; }
        protected override void OnShutdown() { over = true; }

        void Listen()
        {
            while (!over)
            {
                try
                {
                    SecurityIdentifier person;
                    using (RegistryKey key = Registry.LocalMachine.OpenSubKey(Key)) person = new SecurityIdentifier((string)key.GetValue("Person"));
                    PipeSecurity only = new PipeSecurity();
                    only.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.NetworkSid, null), PipeAccessRights.FullControl, AccessControlType.Deny));
                    only.AddAccessRule(new PipeAccessRule(person, PipeAccessRights.ReadWrite, AccessControlType.Allow));
                    only.AddAccessRule(new PipeAccessRule(Windows, PipeAccessRights.FullControl, AccessControlType.Allow));
                    using (NamedPipeServerStream pipe = new NamedPipeServerStream(Pipe, PipeDirection.InOut, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous, 256, 256, only))
                    {
                        pipe.WaitForConnection();
                        byte[] given = new byte[64];
                        IAsyncResult reading = pipe.BeginRead(given, 0, given.Length, null, null);
                        if (!reading.AsyncWaitHandle.WaitOne(3000)) continue;       // somebody who says nothing doesn't keep the others out
                        string asked = Encoding.ASCII.GetString(given, 0, pipe.EndRead(reading)).Trim();
                        byte[] answer = Encoding.ASCII.GetBytes((asked == "unlock" ? Open(person) : asked == "state" ? State(person) : "what") + "\n");
                        pipe.Write(answer, 0, answer.Length);
                        pipe.WaitForPipeDrain();
                    }
                }
                catch (Exception problem)
                {
                    try { EventLog.WriteEntry(Name, problem.ToString(), EventLogEntryType.Warning); } catch (Exception) { }
                    Thread.Sleep(1000);
                }
            }
        }

        static int Get(string name)
        {
            using (RegistryKey key = Registry.LocalMachine.OpenSubKey(Key)) return (int)key.GetValue(name, 0);
        }

        static void Set(string name, int value)
        {
            using (RegistryKey key = Registry.LocalMachine.OpenSubKey(Key, true)) key.SetValue(name, value);
        }

        static string State(SecurityIdentifier person)
        {
            int session = Sessions.Of(person);
            return session < 0 ? "elsewhere" : Get("Refused") >= Refusals ? "again" : Sessions.Locked(session) ? "locked" : "open";
        }

        static string Open(SecurityIdentifier person)
        {
            string state = State(person);
            if (state != "locked") return state;
            using (RegistryKey rules = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System"))
                if (rules != null && rules.GetValue("DisableCAD") is int && (int)rules.GetValue("DisableCAD") == 0) return "keys";
            int session = Sessions.Of(person);
            Type(session);
            for (int i = 0; i < 40 && Sessions.Locked(session); i++) Thread.Sleep(200);
            bool open = !Sessions.Locked(session);
            Set("Refused", open ? 0 : Get("Refused") + 1);
            return open ? "ok" : "refused";
        }

        /// Starts this program once more, as Windows itself but on the screen that the person sees.
        static void Type(int session)
        {
            IntPtr own, copy;
            if (!Native.OpenProcessToken(Process.GetCurrentProcess().Handle, 0xF01FF, out own)) throw new Win32Exception();
            try
            {
                if (!Native.DuplicateTokenEx(own, 0x2000000, IntPtr.Zero, 2, 1, out copy)) throw new Win32Exception();
                try
                {
                    if (!Native.SetTokenInformation(copy, 12, ref session, 4)) throw new Win32Exception();
                    Native.STARTUPINFO how = new Native.STARTUPINFO { desktop = @"winsta0\winlogon" };
                    how.size = Marshal.SizeOf(how);
                    Native.PROCESS_INFORMATION child;
                    StringBuilder line = new StringBuilder("\"" + Installed + "\" type " + session);
                    if (!Native.CreateProcessAsUser(copy, Installed, line, IntPtr.Zero, IntPtr.Zero, false, 0x08000000, IntPtr.Zero, Folder, ref how, out child))
                        throw new Win32Exception();
                    Native.WaitForSingleObject(child.process, 25000);
                    Native.TerminateProcess(child.process, 9);      // nothing, if it ended by itself
                    Native.CloseHandle(child.thread);
                    Native.CloseHandle(child.process);
                }
                finally { Native.CloseHandle(copy); }
            }
            finally { Native.CloseHandle(own); }
        }
    }

    static class Sessions
    {
        /// The session of this person that is on the screen, or -1.
        public static int Of(SecurityIdentifier person)
        {
            IntPtr all;
            int count;
            if (!Native.WTSEnumerateSessions(IntPtr.Zero, 0, 1, out all, out count)) throw new Win32Exception();
            try
            {
                for (int i = 0; i < count; i++)
                {
                    Native.SESSION s = (Native.SESSION)Marshal.PtrToStructure(new IntPtr(all.ToInt64() + i * Marshal.SizeOf(typeof(Native.SESSION))), typeof(Native.SESSION));
                    if (s.state != 0) continue;
                    string user = Words(s.id, 5), domain = Words(s.id, 7);
                    if (user == "") continue;
                    try
                    {
                        if (new NTAccount(domain, user).Translate(typeof(SecurityIdentifier)).Equals(person)) return s.id;
                    }
                    catch (IdentityNotMappedException) { }
                }
            }
            finally { Native.WTSFreeMemory(all); }
            return -1;
        }

        static string Words(int session, int what)
        {
            IntPtr found;
            int size;
            if (!Native.WTSQuerySessionInformation(IntPtr.Zero, session, what, out found, out size)) return "";
            try { return Marshal.PtrToStringUni(found) ?? ""; }
            finally { Native.WTSFreeMemory(found); }
        }

        public static bool Locked(int session)
        {
            IntPtr found;
            int size;
            if (!Native.WTSQuerySessionInformation(IntPtr.Zero, session, 25, out found, out size)) throw new Win32Exception();
            try { return Marshal.ReadInt32(found, 16) == 0; }      // level, (nothing), id, state, and then 0 for locked and 1 for open
            finally { Native.WTSFreeMemory(found); }
        }
    }

    // -- typing on the lock screen ---------------------------------------------------------------------------------------------------

    static class Typing
    {
        public static int Run(int session)
        {
            string secret;
            bool pin;
            using (RegistryKey key = Registry.LocalMachine.OpenSubKey(Key))
            {
                secret = Encoding.UTF8.GetString(ProtectedData.Unprotect((byte[])key.GetValue("Secret"), Salt, DataProtectionScope.LocalMachine));
                pin = (int)key.GetValue("Pin", 0) == 1;
            }
            // The picture with the clock lies in front, and any key takes it away. It isn't always on the same desktop as the box for the password.
            Look("start");
            for (int i = 0; i < 20 && Front() != "Winlogon"; i++)
            {
                Press(0x11);        // Ctrl: it does nothing anywhere else
                Thread.Sleep(400);
            }
            if (Front() != "Winlogon" || !Sessions.Locked(session)) return 4;
            Press(0x08);
            for (int i = 0; i < 6; i++) { Thread.Sleep(500); Look("wait"); }
            Front();
            for (int i = 0; i < 3; i++) Press(0x08);
            Key_(0x11, false); Press(0x41); Key_(0x11, true);       // what somebody left in it goes away
            Press(0x08);
            Thread.Sleep(100);
            foreach (char letter in secret)
            {
                Letter(letter, false);
                Letter(letter, true);
                Thread.Sleep(15);
            }
            Look("typed");
            // A PIN is taken as soon as it is complete. Then Enter would land in whatever is open behind the lock screen.
            for (int i = 0; pin && i < 8 && Sessions.Locked(session); i++) Thread.Sleep(200);
            if (Sessions.Locked(session) && Front() == "Winlogon") Press(0x0D);
            for (int i = 0; i < 8; i++) { Thread.Sleep(500); Look("after"); }
            return 0;
        }

        static int looks;
        static void Look(string what)
        {
            System.IO.Directory.CreateDirectory(@"C:\look");
            string line = DateTime.Now.ToString("HH:mm:ss.fff ") + what + " front=" + Front() + " pid=" + Process.GetCurrentProcess().Id;
            try
            {
                using (System.Drawing.Bitmap b = new System.Drawing.Bitmap(1024, 768))
                {
                    using (System.Drawing.Graphics g = System.Drawing.Graphics.FromImage(b)) g.CopyFromScreen(0, 0, 0, 0, b.Size);
                    b.Save(@"C:\look\" + (looks++).ToString("00") + "-" + DateTime.Now.ToString("HHmmss") + "-" + what + ".png");
                }
            }
            catch (Exception e) { line += " " + e.Message; }
            System.IO.File.AppendAllText(@"C:\look\log.txt", line + "\r\n");
        }

        /// Goes to the desktop that is on the screen now, and says what it is called.
        static string Front()
        {
            IntPtr desktop = Native.OpenInputDesktop(0, false, 0x1FF);
            if (desktop == IntPtr.Zero) return "";
            Native.SetThreadDesktop(desktop);
            StringBuilder name = new StringBuilder(100);
            int size;
            Native.GetUserObjectInformation(desktop, 2, name, 200, out size);
            return name.ToString();
        }

        static void Press(ushort key) { Key_(key, false); Key_(key, true); Thread.Sleep(30); }
        static void Key_(ushort key, bool up) { Send(new Native.INPUT { type = 1, key = key, flags = up ? 2u : 0u }); }
        static void Letter(char letter, bool up) { Send(new Native.INPUT { type = 1, scan = letter, flags = up ? 6u : 4u }); }

        static void Send(Native.INPUT what)
        {
            if (Native.SendInput(1, new[] { what }, Marshal.SizeOf(typeof(Native.INPUT))) != 1) throw new Win32Exception();
        }
    }

    static class Native
    {
        [StructLayout(LayoutKind.Explicit, Size = 40)]
        public struct INPUT
        {
            [FieldOffset(0)] public uint type;
            [FieldOffset(8)] public ushort key;
            [FieldOffset(10)] public ushort scan;
            [FieldOffset(12)] public uint flags;
            [FieldOffset(16)] public uint time;
            [FieldOffset(24)] public IntPtr extra;
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        public struct STARTUPINFO
        {
            public int size;
            public string reserved, desktop, title;
            public int x, y, width, height, columns, rows, fill, flags;
            public short show, more;
            public IntPtr rest, input, output, error;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct PROCESS_INFORMATION { public IntPtr process, thread; public int id, threadId; }

        [StructLayout(LayoutKind.Sequential)]
        public struct SESSION { public int id; public IntPtr station; public int state; }

        [DllImport("user32.dll", SetLastError = true)] public static extern uint SendInput(uint count, INPUT[] what, int size);
        [DllImport("user32.dll", SetLastError = true)] public static extern IntPtr OpenInputDesktop(uint flags, bool inherit, uint access);
        [DllImport("user32.dll", SetLastError = true)] public static extern bool SetThreadDesktop(IntPtr desktop);
        [DllImport("user32.dll", SetLastError = true, CharSet = CharSet.Unicode, EntryPoint = "GetUserObjectInformationW")]
        public static extern bool GetUserObjectInformation(IntPtr what, int index, StringBuilder into, int size, out int needed);
        [DllImport("wtsapi32.dll", SetLastError = true, EntryPoint = "WTSEnumerateSessionsW")]
        public static extern bool WTSEnumerateSessions(IntPtr server, int reserved, int version, out IntPtr sessions, out int count);
        [DllImport("wtsapi32.dll", SetLastError = true, EntryPoint = "WTSQuerySessionInformationW")]
        public static extern bool WTSQuerySessionInformation(IntPtr server, int session, int what, out IntPtr found, out int size);
        [DllImport("wtsapi32.dll")] public static extern void WTSFreeMemory(IntPtr memory);
        [DllImport("advapi32.dll", SetLastError = true)] public static extern bool OpenProcessToken(IntPtr process, uint access, out IntPtr token);
        [DllImport("advapi32.dll", SetLastError = true)]
        public static extern bool DuplicateTokenEx(IntPtr token, uint access, IntPtr attributes, int level, int kind, out IntPtr copy);
        [DllImport("advapi32.dll", SetLastError = true)] public static extern bool SetTokenInformation(IntPtr token, int what, ref int value, int size);
        [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode, EntryPoint = "CreateProcessAsUserW")]
        public static extern bool CreateProcessAsUser(IntPtr token, string program, StringBuilder line, IntPtr process, IntPtr thread, bool inherit, uint flags,
                                                      IntPtr environment, string folder, ref STARTUPINFO how, out PROCESS_INFORMATION child);
        [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode, EntryPoint = "LogonUserW")]
        public static extern bool LogonUser(string user, string domain, string secret, int kind, int provider, out IntPtr token);
        [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode, EntryPoint = "OpenSCManagerW")]
        public static extern IntPtr OpenSCManager(string machine, string database, uint access);
        [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode, EntryPoint = "OpenServiceW")]
        public static extern IntPtr OpenService(IntPtr manager, string name, uint access);
        [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode, EntryPoint = "CreateServiceW")]
        public static extern IntPtr CreateService(IntPtr manager, string name, string shown, uint access, uint kind, uint start, uint errors, string program,
                                                  string group, IntPtr tag, string needs, string account, string secret);
        [DllImport("advapi32.dll", SetLastError = true)] public static extern bool DeleteService(IntPtr service);
        [DllImport("advapi32.dll")] public static extern bool CloseServiceHandle(IntPtr handle);
        [DllImport("kernel32.dll")] public static extern bool CloseHandle(IntPtr handle);
        [DllImport("kernel32.dll")] public static extern uint WaitForSingleObject(IntPtr handle, uint milliseconds);
        [DllImport("kernel32.dll")] public static extern bool TerminateProcess(IntPtr process, uint code);
    }
}
