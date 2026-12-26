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

# With the real models: seeing, speaking and hearing.
$env:CHEDDAR_HOME = "$env:TEMP\first"
$env:CHEDDAR_RELEASES = "http://127.0.0.1:9"
& $python -P -m cheddar download
if ($LASTEXITCODE) { throw "The models didn't arrive" }
@'
import time
import numpy as np
from cheddar.detect import Detector, Embedder, Words
from cheddar.faces import Faces
from cheddar.voice import Ears, Mouth, after_wake, resample
picture = np.random.default_rng(1).integers(0, 255, (720, 1280, 3), np.uint8)
detector = Detector()
began = time.time()
detector.quick(picture)
print(f"A look takes {time.time() - began:.1f} seconds with the {detector.size} detector.")
assert Embedder()([picture]).shape == (1, 768)
Words(), Faces()
samples, rate = Mouth().say("Hey Cheddar, where are my keys?")
sound = np.concatenate([np.zeros(8000, np.float32), resample(samples, rate), np.zeros(16000, np.float32)])
ears = Ears()
heard = [ears.transcribe(s) for i in range(0, len(sound), 1600) for s in ears.feed(sound[i:i + 1600])]
print("It heard:", heard)
assert len(heard) == 1 and "where are my keys" in after_wake(heard[0]).lower()
'@ | Set-Content -Encoding utf8 "$env:TEMP\models.py"
& $python -P "$env:TEMP\models.py"
if ($LASTEXITCODE) { throw "The models don't work" }

# The whole program with them, and starting it the way signing in to Windows does.
function Wait-Page {
    foreach ($i in 1..120) {
        try { return Invoke-RestMethod "http://127.0.0.1:8777/api/settings" -TimeoutSec 20 } catch { Start-Sleep 1 }
    }
    throw "It didn't start"
}
New-Item -ItemType Directory -Force $env:CHEDDAR_HOME | Out-Null
'{"camera": ["browser"], "port": 8777}' | Set-Content -Encoding ascii "$env:CHEDDAR_HOME\settings.json"
Start-Process "$home_\Cheddar.exe" "--tray"
if (-not (Wait-Page).can_add) { throw "It started without its eyes" }
$body = @{ Method = "Post"; Headers = @{ "X-Cheddar" = "1" } }
Invoke-RestMethod "http://127.0.0.1:8777/api/autostart" @body -Body '{"on": true}'
Setup "$home_\Cheddar.exe" "--quit"
Start-Process "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup\Cheddar.cmd" -WindowStyle Hidden
if (-not (Wait-Page).update.autostart) { throw "It doesn't know that it starts by itself" }
"ok: the real models work, and so does starting at sign-in"

# Installing over a Cheddar that runs stops it first, and then the version is the one of the installer again.
Setup "dist\Cheddar-Setup.exe" "/VERYSILENT /SUPPRESSMSGBOXES"
if (Get-Process Cheddar -ErrorAction Ignore) { throw "It still runs" }
$version = & $python -P -m cheddar --version
if ($version -ne (Get-Content dist\update.json | ConvertFrom-Json).version) { throw "Version $version after installing again" }

Setup "$home_\unins000.exe" "/VERYSILENT /SUPPRESSMSGBOXES"
Start-Sleep 3
if (Test-Path $python) { throw "Something stayed behind" }
if (Test-Path "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup\Cheddar.cmd") { throw "It would still start at sign-in" }
if (-not (Test-Path "$env:CHEDDAR_HOME\cheddar.db")) { throw "Removing the program removed the memory" }
"All good."
