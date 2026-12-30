# Locks this computer and lets CheddarUnlock.exe open it again, with a password that is made up here. For GitHub's Windows machines only:
# it changes the password of whoever runs it.
$ErrorActionPreference = "Stop"
$exe = Resolve-Path $args[0]
if (-not $env:GITHUB_ACTIONS) { throw "This changes your password." }

function Ask($word) {
    $pipe = New-Object IO.Pipes.NamedPipeClientStream(".", "cheddar-unlock", "InOut")
    $pipe.Connect(5000)
    $bytes = [Text.Encoding]::ASCII.GetBytes($word)
    $pipe.Write($bytes, 0, $bytes.Length)
    $answer = (New-Object IO.StreamReader($pipe)).ReadLine()
    $pipe.Dispose()
    "$(Get-Date -Format HH:mm:ss) ${word}: $answer" | Out-Host
    $answer
}
function Setup-With($secret) {
    # Not through PowerShell's own pipe, which waits for no window
    $how = New-Object Diagnostics.ProcessStartInfo($exe, "setup $sid --from-stdin")
    $how.UseShellExecute = $false; $how.RedirectStandardInput = $true; $how.RedirectStandardError = $true
    $run = [Diagnostics.Process]::Start($how)
    $bytes = [Text.Encoding]::UTF8.GetBytes("$secret`n")
    $run.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length); $run.StandardInput.Close()
    $said = $run.StandardError.ReadToEnd(); $run.WaitForExit()
    if ($run.ExitCode) { throw "Setting it up: $($run.ExitCode) $said" }
}
function Lock-Now {
    rundll32.exe user32.dll,LockWorkStation
    foreach ($i in 1..30) { if ((Ask "state") -eq "locked") { return }; Start-Sleep 1 }
    throw "It didn't lock"
}

query session
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$password = 'Ch3ddar "päss" ' + [Guid]::NewGuid().ToString("N").Substring(0, 8)
$account = [ADSI]"WinNT://$env:COMPUTERNAME/$env:USERNAME,user"
$account.SetPassword($password); $account.SetInfo()
Set-ItemProperty HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System DisableCAD 1 -Type DWord

Setup-With "password $password"
if ((Get-Acl "HKLM:\SOFTWARE\Cheddar Unlock").Access.IdentityReference.Value -match "Users") { throw "Others can read it" }
if ((Ask "state") -ne "open") { throw "It isn't locked yet" }
if ((Ask "unlock") -ne "open") { throw "There was nothing to unlock" }
foreach ($round in 1, 2) {
    Lock-Now
    if ((Ask "unlock") -ne "ok") { Get-WinEvent -LogName Application -MaxEvents 5 | Format-List TimeCreated, ProviderName, Message | Out-Host; throw "It stayed locked" }
}
Setup-With "password wrong one"
Lock-Now
$said = (Ask "unlock"), (Ask "unlock"), (Ask "unlock")
if ("$said" -ne "refused refused again") { throw "With a wrong password: $said" }
Setup-With "password $password"
if ((Ask "unlock") -ne "ok") { throw "Not after typing it in anew" }
& $exe remove | Out-Host
Start-Sleep 2
if ((Test-Path "HKLM:\SOFTWARE\Cheddar Unlock") -or (Test-Path "$env:ProgramFiles\Cheddar Unlock") -or (Get-Service CheddarUnlock -ErrorAction Ignore)) { throw "Something stayed behind" }
"The lock screen opens, and only with the right password."
