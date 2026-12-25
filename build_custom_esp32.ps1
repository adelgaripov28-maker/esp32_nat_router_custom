# Builds the ESP32 (Wemos Lolin) variant with the traffic OLED enabled.
# Requires ESP-IDF 5.5.x. Run from anywhere: .\build_custom_esp32.ps1
$ErrorActionPreference = "Stop"

$project = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
Set-Location $project

# Support both classic ESP-IDF installer and the newer EIM (activation script)
if (-not $env:IDF_TOOLS_PATH) { $env:IDF_TOOLS_PATH = Join-Path $env:SystemDrive "Espressif" }
if (-not $env:IDF_PYTHON_ENV_PATH -and (Test-Path (Join-Path $env:IDF_TOOLS_PATH "python_env\idf5.5_py3.11_env"))) {
    $env:IDF_PYTHON_ENV_PATH = Join-Path $env:IDF_TOOLS_PATH "python_env\idf5.5_py3.11_env"
}

$idfCandidates = @(
    (Join-Path $env:SystemDrive "Espressif\frameworks\esp-idf-v5.5.7\export.ps1"),
    (Join-Path $env:USERPROFILE "esp-idf\export.ps1"),
    (Join-Path $env:SystemDrive "esp\v5.5.7\esp-idf\export.ps1"),
    (Join-Path $env:SystemDrive "esp\tools\Microsoft.v5.5.7.PowerShell_activate.ps1")
) | Where-Object { Test-Path $_ }

if (-not $idfCandidates) {
    $idfCandidates = Get-ChildItem -Path (Join-Path $env:SystemDrive "esp\tools"), `
                                        (Join-Path $env:SystemDrive "Espressif\tools") `
                     -Filter "*activate.ps1" -ErrorAction SilentlyContinue |
                     Select-Object -First 1 -ExpandProperty FullName
}

if ($idfCandidates) {
    # export.ps1 пишет статус в stderr — не даём PowerShell 5.1 превратить это в ошибку
    $oldPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { . ($idfCandidates | Select-Object -First 1) }
    finally { $ErrorActionPreference = $oldPref }
} elseif (-not (Get-Command idf.py -ErrorAction SilentlyContinue)) {
    throw "ESP-IDF not found. Install ESP-IDF 5.5.x first (or set IDF_PATH / export.ps1)."
}

$buildDir = "build_esp32_oled"
$configFile = "sdkconfig.esp32_oled"
$idfArgs = @("-B", $buildDir, "-D", "SDKCONFIG=$configFile", "-D", "SDKCONFIG_DEFAULTS=sdkconfig.defaults")

Write-Host "==> ESP-IDF target esp32 (OLED SDA 21 / SCL 22)" -ForegroundColor Cyan
# set-target включает fullclean — запускаем только при первой сборке
if (-not (Test-Path (Join-Path $project "$buildDir\config\sdkconfig"))) {
    idf.py @idfArgs set-target esp32
    if ($LASTEXITCODE -ne 0) { throw "set-target failed" }
}

Write-Host "==> Building..." -ForegroundColor Cyan
idf.py @idfArgs build
if ($LASTEXITCODE -ne 0) { throw "build failed" }

$out = Join-Path $project "firmware_esp32_oled"
New-Item -ItemType Directory -Force -Path $out | Out-Null

$files = @(
    @{ From = "$buildDir\esp32_nat_router.bin";            To = "esp32_nat_router.bin" },
    @{ From = "$buildDir\bootloader\bootloader.bin";        To = "bootloader.bin" },
    @{ From = "$buildDir\partition_table\partition-table.bin"; To = "partition-table.bin" },
    @{ From = "$buildDir\ota_data_initial.bin";            To = "ota_data_initial.bin" },
    @{ From = "$buildDir\esp32_nat_router-merged.bin";      To = "esp32_nat_router-merged.bin" }
)

foreach ($f in $files) {
    $src = Join-Path $project $f.From
    if (Test-Path $src) {
        Copy-Item $src (Join-Path $out $f.To) -Force
        Write-Host ("  copied " + $f.To) -ForegroundColor Green
    }
}

@(
    "ESP32 NAT Router Build Information",
    "=================================",
    "Target: ESP32 (Wemos Lolin + OLED 128x64) (esp32_oled)",
    "Build Time: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')",
    "Binary Files: 4",
    "Build Directory: $buildDir"
) | Set-Content -Path (Join-Path $out "build_info.txt") -Encoding ASCII

Write-Host "==> Done. Binaries in $out" -ForegroundColor Cyan
Get-ChildItem $out -File | Select-Object Name, Length
