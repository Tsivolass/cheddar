# Installs dist\Cheddar-Setup.exe the way a person would, tries it, and removes it again. For GitHub's Windows machines.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
$home_ = "$env:LOCALAPPDATA\Programs\Cheddar"
$python = "$home_\python\python.exe"

function Setup($file, $words) {
    $done = Start-Process $file -ArgumentList $words -Wait -PassThru
    if ($done.ExitCode -ne 0) { throw "$file ended with $($done.ExitCode)" }
}
Setup "dist\Cheddar-Setup.exe" "/VERYSILENT /SUPPRESSMSGBOXES /LOG=$env:TEMP\setup.log"
if (-not (Test-Path "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Cheddar.lnk")) { throw "Nothing in the Start menu" }

# Everything it needs is inside, also Microsoft's C++ files, and nothing comes from another Python.
& $python -P -c @'
import ctypes, sys, cv2, numpy, onnxruntime, sherpa_onnx, sounddevice, cryptography, anthropic
kernel = ctypes.WinDLL('kernel32'); kernel.GetModuleHandleW.restype = ctypes.c_void_p
for name in ('msvcp140.dll', 'vcruntime140_1.dll'):
    path = ctypes.create_unicode_buffer(500)
    kernel.GetModuleFileNameW(ctypes.c_void_p(kernel.GetModuleHandleW(name)), path, 500)
    print(path.value)
    assert path.value.lower().startswith(sys.prefix.lower()), path.value
assert all(m.__file__.lower().startswith(sys.prefix.lower()) for m in (cv2, numpy, onnxruntime, sherpa_onnx))
'@
if ($LASTEXITCODE) { throw "Something is missing in it" }

python tools\check_update.py "$home_\Cheddar.exe"
if ($LASTEXITCODE) { throw "The update check failed" }

# The first start, as somebody new sees it.
$env:CHEDDAR_HOME = "$env:TEMP\first"
$env:CHEDDAR_RELEASES = "http://127.0.0.1:9"
New-Item -ItemType Directory -Force $env:CHEDDAR_HOME | Out-Null
'{"camera": ["none"], "port": 8777}' | Set-Content -Encoding ascii "$env:CHEDDAR_HOME\settings.json"
Start-Process "$home_\Cheddar.exe"
Start-Sleep 6
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$screen = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$picture = New-Object System.Drawing.Bitmap $screen.Width, $screen.Height
[System.Drawing.Graphics]::FromImage($picture).CopyFromScreen(0, 0, 0, 0, $picture.Size)
$picture.Save("$pwd\dist\window.png")

# Installing over a Cheddar that runs stops it first, and then the version is the one of the installer again.
Setup "dist\Cheddar-Setup.exe" "/VERYSILENT /SUPPRESSMSGBOXES"
if (Get-Process Cheddar -ErrorAction Ignore) { throw "It still runs" }
$version = & $python -P -m cheddar --version
if ($version -ne (Get-Content dist\update.json | ConvertFrom-Json).version) { throw "Version $version after installing again" }

Setup "$home_\unins000.exe" "/VERYSILENT /SUPPRESSMSGBOXES"
Start-Sleep 3
if (Test-Path $python) { throw "Something stayed behind" }
if (-not (Test-Path "$env:CHEDDAR_HOME\cheddar.db")) { throw "Removing the program removed the memory" }
"All good."
