# Installerar, uppdaterar eller avinstallerar POcam för den här användaren (ingen admin).
#   Programmet:   %LOCALAPPDATA%\POcam
#   Genvägar:     Start-menyn (POcam, Avinstallera POcam) och skrivbordet
#   Avinstallera: Inställningar > Appar, eller avinstallera_windows.bat
# Inställningar, verktyg, material och maskiner ligger i %USERPROFILE%\.cnccam och i
# registret (HKCU\Software\CNCCAM) och rörs inte vid uppdatering.
param([switch]$Avinstallera)
$ErrorActionPreference = "Stop"
$Src = Split-Path -Parent $MyInvocation.MyCommand.Path
$Dest = Join-Path $env:LOCALAPPDATA "POcam"
$StartMenu = Join-Path ([Environment]::GetFolderPath("Programs")) "POcam"
$Desktop = [Environment]::GetFolderPath("Desktop")
$UninstKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\POcam"

function Remove-Shortcuts {
    if (Test-Path $StartMenu) { Remove-Item $StartMenu -Recurse -Force }
    $lnk = Join-Path $Desktop "POcam.lnk"
    if (Test-Path $lnk) { Remove-Item $lnk -Force }
    if (Test-Path $UninstKey) { Remove-Item $UninstKey -Recurse -Force }
}

if ($Avinstallera) {
    $svar = Read-Host "Ta bort POcam från $Dest ? (j/N)"
    if ($svar -notmatch '^(j|ja|y)$') { Write-Host "Avbrutet."; exit 0 }
    Remove-Shortcuts
    if ((Test-Path $Dest) -and ($Src -ne $Dest)) { Remove-Item $Dest -Recurse -Force }
    elseif (Test-Path $Dest) {
        # Skriptet körs inifrån mappen: ta bort den när skriptet är klart
        Start-Process -WindowStyle Hidden -WorkingDirectory $env:TEMP cmd.exe -ArgumentList "/c timeout /t 4 >nul & rmdir /s /q `"$Dest`""
    }
    Write-Host "POcam är borttaget."
    $svar = Read-Host "Ta också bort dina inställningar, verktyg, material och maskiner? (j/N)"
    if ($svar -match '^(j|ja|y)$') {
        $data = Join-Path $env:USERPROFILE ".cnccam"
        if (Test-Path $data) { Remove-Item $data -Recurse -Force }
        foreach ($k in "HKCU:\Software\CNCCAM", "HKCU:\Software\cnccam") {
            if (Test-Path $k) { Remove-Item $k -Recurse -Force }
        }
        Write-Host "Inställningarna är borttagna."
    } else { Write-Host "Inställningarna finns kvar i $env:USERPROFILE\.cnccam." }
    Read-Host "Tryck Enter för att stänga" | Out-Null
    exit 0
}

# --- Python
$PyExe = $null; $PyArgs = @()
foreach ($cand in @(@{exe = "py"; args = @("-3")}, @{exe = "python"; args = @()})) {
    try {
        $v = & $cand.exe @($cand.args + @("-c", "import sys; print('%d.%d' % sys.version_info[:2])")) 2>$null
        if ($LASTEXITCODE -eq 0 -and $v) {
            $parts = "$v".Trim().Split(".")
            if ([int]$parts[0] -eq 3 -and [int]$parts[1] -ge 10) {
                $PyExe = $cand.exe; $PyArgs = $cand.args; break
            }
        }
    } catch { }
}
if (-not $PyExe) {
    Write-Host "Python 3.10 eller senare saknas. Hämta det från https://www.python.org/downloads/"
    Write-Host "och kryssa i 'Add Python to PATH' när du installerar. Kör sedan installera_windows.bat igen."
    exit 1
}

$initPy = Get-Content (Join-Path $Src "cnccam\__init__.py") -Raw
$Version = [regex]::Match($initPy, '__version__ = "([^"]+)"').Groups[1].Value
if (Test-Path (Join-Path $Dest "cnccam\__init__.py")) {
    $old = [regex]::Match((Get-Content (Join-Path $Dest "cnccam\__init__.py") -Raw), '__version__ = "([^"]+)"').Groups[1].Value
    Write-Host "Uppdaterar POcam $old -> $Version i $Dest"
} else {
    Write-Host "Installerar POcam $Version i $Dest"
}
New-Item -ItemType Directory -Force -Path $Dest | Out-Null

# --- Programfilerna: bytas ut helt, men Python-miljön (venv) behålls
if ($Src -ne $Dest) {
    foreach ($d in "cnccam", "examples", "tests") {
        $p = Join-Path $Dest $d
        if (Test-Path $p) { Remove-Item $p -Recurse -Force }
    }
    foreach ($f in "cnccam", "examples", "tests", "README.md", "requirements.txt", "main.py",
                   "starta_windows.bat", "felsok_windows.bat", "lattas_cnc_windows.bat", "installera_windows.bat",
                   "installera_windows.ps1", "avinstallera_windows.bat") {
        $p = Join-Path $Src $f
        if (Test-Path $p) { Copy-Item $p -Destination $Dest -Recurse -Force }
    }
    Get-ChildItem (Join-Path $Dest "cnccam") -Recurse -Directory -Filter "__pycache__" |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
}

# --- Python-miljön och delarna programmet behöver
$venvPy = Join-Path $Dest "venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Write-Host "Skapar Python-miljön (tar några minuter första gången)..."
    & $PyExe @($PyArgs + @("-m", "venv", (Join-Path $Dest "venv")))
    if ($LASTEXITCODE -ne 0) { throw "Kunde inte skapa Python-miljön" }
    & $venvPy -m pip install --upgrade pip
}
& $venvPy -m cnccam.deps
if ($LASTEXITCODE -ne 0) { throw "Kunde inte installera det POcam behöver (pip)" }

# --- Genvägar
$pyw = Join-Path $Dest "venv\Scripts\pythonw.exe"
$ico = Join-Path $Dest "cnccam\gui\assets\pocam.ico"
$shell = New-Object -ComObject WScript.Shell
function New-Shortcut($path, $target, $arguments, $description) {
    $s = $shell.CreateShortcut($path)
    $s.TargetPath = $target
    $s.Arguments = $arguments
    $s.WorkingDirectory = $Dest
    $s.IconLocation = "$ico,0"
    $s.Description = $description
    $s.Save()
}
New-Item -ItemType Directory -Force -Path $StartMenu | Out-Null
New-Shortcut (Join-Path $StartMenu "POcam.lnk") $pyw "-m cnccam" "POcam: CAM för CNC-fräs"
New-Shortcut (Join-Path $StartMenu "Låtsas-CNC (testa Skicka).lnk") $pyw "-m cnccam.grblsim" "Testa Skicka utan maskin"
New-Shortcut (Join-Path $StartMenu "POcam felsökning (visar fel).lnk") (Join-Path $Dest "felsok_windows.bat") "" "Startar POcam med ett fönster som visar fel"
New-Shortcut (Join-Path $StartMenu "Avinstallera POcam.lnk") (Join-Path $Dest "avinstallera_windows.bat") "" "Ta bort POcam"
New-Shortcut (Join-Path $Desktop "POcam.lnk") $pyw "-m cnccam" "POcam: CAM för CNC-fräs"

# --- Syns under Inställningar > Appar (avinstallera därifrån)
New-Item -Path $UninstKey -Force | Out-Null
$props = @{
    DisplayName = "POcam"; DisplayVersion = $Version; Publisher = "POcam"
    DisplayIcon = $ico; InstallLocation = $Dest
    UninstallString = "`"" + (Join-Path $Dest "avinstallera_windows.bat") + "`""
}
foreach ($k in $props.Keys) { New-ItemProperty -Path $UninstKey -Name $k -Value $props[$k] -PropertyType String -Force | Out-Null }
New-ItemProperty -Path $UninstKey -Name NoModify -Value 1 -PropertyType DWord -Force | Out-Null
New-ItemProperty -Path $UninstKey -Name NoRepair -Value 1 -PropertyType DWord -Force | Out-Null

Write-Host ""
Write-Host "Klart! POcam $Version finns i Start-menyn och på skrivbordet."
Write-Host "Uppdatera: packa upp en ny version och kör installera_windows.bat igen."
Write-Host "Avinstallera: Inställningar > Appar > POcam, eller Start-menyn > POcam > Avinstallera POcam."
