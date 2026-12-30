# Builds dist\Cheddar-Setup.exe, the wheel and update.json. Runs on GitHub's Windows machines, with Python on the PATH.
$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true
Set-Location (Split-Path $PSScriptRoot)
Remove-Item -Recurse -Force dist, build -ErrorAction Ignore
$app = "build\app"
New-Item -ItemType Directory -Force dist, $app | Out-Null

# A Python of its own, so that nothing on the computer matters and nothing on it is changed.
$base = python -c "import sys; print(sys.base_prefix)"
Copy-Item -Recurse $base "$app\python"
foreach ($unused in "Doc", "include", "libs", "Lib\test", "Lib\idlelib", "Lib\turtledemo", "Tools", "Scripts", "Lib\site-packages\setuptools") {
    Remove-Item -Recurse -Force "$app\python\$unused" -ErrorAction Ignore
}
$own = Resolve-Path "$app\python\python.exe"

# It has to be in the wheel, so that a Cheddar that updates itself gets it too.
$csc = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
& $csc /nologo /target:winexe /optimize /platform:x64 /out:cheddar\CheddarUnlock.exe /win32icon:windows\cheddar.ico /win32manifest:windows\app.manifest `
    /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.ServiceProcess.dll /r:System.Security.dll windows\Unlock.cs

python -m pip wheel --quiet --no-deps -w dist .
$version = python tools\release.py dist
$wheel = (Get-ChildItem dist\cheddar-*.whl).FullName
& $own -m pip install --quiet --only-binary ":all:" --no-compile --no-warn-script-location $wheel

# The neural networks need Microsoft's C++ files, which a new computer may not have. Next to python.exe they are found.
$studio = & "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -property installationPath
$crt = Get-ChildItem "$studio\VC\Redist\MSVC\*\x64\Microsoft.VC*.CRT" -Directory | Sort-Object FullName | Select-Object -Last 1
if (-not $crt) { throw "No C++ files found in $studio" }
Copy-Item "$crt\*.dll" "$app\python"

& $csc /nologo /target:winexe /optimize /platform:x64 "/out:$app\Cheddar.exe" `
    /win32icon:windows\cheddar.ico /win32manifest:windows\app.manifest /r:System.Windows.Forms.dll /r:System.Drawing.dll windows\Cheddar.cs
Copy-Item LICENSE $app

$iscc = (Get-Command iscc -ErrorAction Ignore).Source
if (-not $iscc) { $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" }
& $iscc /Qp "/DAppVersion=$version" "/DSource=$(Resolve-Path $app)" "/O$(Resolve-Path dist)" windows\setup.iss
Get-ChildItem dist | Format-Table Name, Length
