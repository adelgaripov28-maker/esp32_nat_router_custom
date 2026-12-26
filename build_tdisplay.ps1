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

# --- Архивация предыдущей сборки в firmware_tdisplay__<версия> ---
$versionFile = Join-Path $out "version.txt"
$newVersion = ($env:FIRMWARE_VERSION, "custom" + (Get-Date -Format 'MMdd-HHmm')) |
              Where-Object { $_ } | Select-Object -First 1
if (Test-Path (Join-Path $out "esp32_nat_router.bin")) {
    $oldVersion = $env:FIRMWARE_VERSION_OLD
    if (-not $oldVersion -and (Test-Path $versionFile)) {
        $oldVersion = (Get-Content $versionFile -ErrorAction SilentlyContinue | Select-Object -First 1).Trim()
    }
    if (-not $oldVersion) {
        $bi = Join-Path $out "build_info.txt"
        if (Test-Path $bi) {
            $m = Select-String -Path $bi -Pattern 'Build Time:\s*(.+)$'
            if ($m) { $oldVersion = "build-" + ($m.Matches[0].Groups[1].Value -replace '[: ]','-') }
        }
    }
    if ($oldVersion) {
        $archive = Join-Path $project "firmware_tdisplay__$oldVersion"
        New-Item -ItemType Directory -Force -Path $archive | Out-Null
        Copy-Item (Join-Path $out "*.bin") $archive -Force
        Copy-Item (Join-Path $out "build_info.txt") $archive -Force -ErrorAction SilentlyContinue
        Copy-Item $versionFile $archive -Force -ErrorAction SilentlyContinue
        Write-Host "  archived previous build -> firmware_tdisplay__$oldVersion" -ForegroundColor Yellow
    }
}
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
  "Version: $newVersion",
  "Binary Files: 4", "Build Directory: $buildDir") |
  Set-Content -Path (Join-Path $out "build_info.txt") -Encoding ASCII
Set-Content -Path $versionFile -Value $newVersion -Encoding ASCII
Write-Host "==> Done. Binaries in $out" -ForegroundColor Cyan
