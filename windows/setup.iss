; Cheddar-Setup.exe. Built by windows/build.ps1, which gives AppVersion and Source.
[Setup]
AppId={{6B0E3B5C-0C3C-4F0B-9C53-CEDDA2000001}
AppName=Cheddar
AppVersion={#AppVersion}
AppPublisher=Cheddar
AppPublisherURL=https://github.com/Tsivolass/cheddar
DefaultDirName={localappdata}\Programs\Cheddar
DisableDirPage=yes
DisableProgramGroupPage=yes
; Only for this user, so no administrator is needed, and Cheddar can update itself.
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputBaseFilename=Cheddar-Setup
SetupIconFile=cheddar.ico
UninstallDisplayIcon={app}\Cheddar.exe
UninstallDisplayName=Cheddar
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=no

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "el"; MessagesFile: "compiler:Languages\Greek.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"

[InstallDelete]
; What an earlier version updated itself with must not get mixed up with what comes now.
Type: filesandordirs; Name: "{app}\python"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Cheddar"; Filename: "{app}\Cheddar.exe"
Name: "{autodesktop}\Cheddar"; Filename: "{app}\Cheddar.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Cheddar.exe"; Description: "{cm:LaunchProgram,Cheddar}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\Cheddar.exe"; Parameters: "--quit"; Flags: waituntilterminated; RunOnceId: "Quit"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"
Type: files; Name: "{userstartup}\Cheddar.cmd"

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\Cheddar.exe')) then
    if not Exec(ExpandConstant('{app}\Cheddar.exe'), '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code) or (Code <> 0) then
      Result := 'Cheddar is still running. Choose Quit in its menu next to the clock, then try again.';
end;
