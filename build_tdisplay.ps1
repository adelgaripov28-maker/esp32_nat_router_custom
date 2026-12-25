# Builds the TTGO T-Display ESP32 variant (ST7789 135x240 SPI).
$ErrorActionPreference = "Stop"
$project = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
Set-Location $project

if (-not $env:IDF_TOOLS_PATH) { $env:IDF_TOOLS_PATH = Join-Path $env:SystemDrive "Espressif" }
if (-not $env:IDF_PYTHON_ENV_PATH -and (Test-Path (Join-Path $env:IDF_TOOLS_PATH "python_env\idf5.5_py3.11_env"))) {
    $env:IDF_PYTHON_ENV_PATH = Join-Path $env:IDF_TOOLS_PATH "python_env\idf5.5_py3.11_env"
}
$idfCandidates = @((Join-Path $env:IDF_TOOLS_PATH "frameworks\esp-idf-v5.5.7\export.ps1"),
                   (Join-Path $env:USERPROFILE "esp-idf\export.ps1")) | Where-Object { Test-Path $_ }
if ($idfCandidates) {
    $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try { . ($idfCandidates | Select-Object -First 1) } finally { $ErrorActionPreference = $old }
} elseif (-not (Get-Command idf.py -ErrorAction SilentlyContinue)) {
    throw "ESP-IDF 5.5.x not found"
}

$buildDir = "build_tdisplay"
$idfArgs = @("-B", $buildDir, "-D", "SDKCONFIG=sdkconfig.tdisplay",
             "-D", "SDKCONFIG_DEFAULTS=sdkconfig.defaults;sdkconfig.defaults.tdisplay")
if (-not (Test-Path (Join-Path $project "$buildDir\config\sdkconfig"))) {
    idf.py @idfArgs set-target esp32
    if ($LASTEXITCODE -ne 0) { throw "set-target failed" }
}
idf.py @idfArgs build
if ($LASTEXITCODE -ne 0) { throw "build failed" }

$out = Join-Path $project "firmware_tdisplay"
New-Item -ItemType Directory -Force -Path $out | Out-Null
foreach ($f in @(
    @{ From = "$buildDir\esp32_nat_router.bin";              To = "esp32_nat_router.bin" },
    @{ From = "$buildDir\bootloader\bootloader.bin";          To = "bootloader.bin" },
    @{ From = "$buildDir\partition_table\partition-table.bin";To = "partition-table.bin" },
    @{ From = "$buildDir\ota_data_initial.bin";              To = "ota_data_initial.bin" }
)) {
    $src = Join-Path $project $f.From
    if (Test-Path $src) { Copy-Item $src (Join-Path $out $f.To) -Force }
}
@("ESP32 NAT Router Build Information", "=================================",
  "Target: TTGO T-Display ESP32 (ST7789 135x240 SPI) (tdisplay)",
  "Build Time: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')",
  "Binary Files: 4", "Build Directory: $buildDir") |
  Set-Content -Path (Join-Path $out "build_info.txt") -Encoding ASCII
Write-Host "==> Done. Binaries in $out" -ForegroundColor Cyan
