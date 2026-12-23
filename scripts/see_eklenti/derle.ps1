# SEE Electrical koprusunu derler ve yalniz bu kullanici icin kaydeder (yonetici izni gerekmez).
#   powershell -ExecutionPolicy Bypass -File see_eklenti\derle.ps1          # derle + kaydet
#   powershell -ExecutionPolicy Bypass -File see_eklenti\derle.ps1 -Kaldir  # kaydi sil
# SEE kapaliyken calistirin; eklenti SEE'nin bir sonraki acilisinda yuklenir.
param(
    [switch]$Kaldir,
    [string]$SeeKlasoru = 'C:\Program Files (x86)\IGE+XAO\SEE Electrical V8R4'
)
$ErrorActionPreference = 'Stop'

$clsid   = '{6E1B3C2A-4F7D-4B8E-9A51-2C7E0D9F3A11}'
$sinif   = 'AktifSee.Kopru'
$hedef   = Join-Path $env:LOCALAPPDATA 'AktifSeeKopru'
$dll     = Join-Path $hedef 'AktifSeeKopru.dll'
$clsAna  = "HKCU\Software\Classes\CLSID\$clsid"
$eklenti = "HKCU\Software\IGE+XAO\See Electrical\Addins\$clsid"

function Invoke-Reg([string[]]$argumanlar) {
    & reg.exe @argumanlar | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "reg.exe basarisiz: $($argumanlar -join ' ')" }
}

if ($Kaldir) {
    foreach ($g in '32', '64') {
        & reg.exe delete $clsAna /f "/reg:$g" 2>$null | Out-Null
        & reg.exe delete $eklenti /f "/reg:$g" 2>$null | Out-Null
    }
    Write-Host "Kayit silindi ($clsid). DLL yerinde birakildi: $dll"
    return
}

if (Get-Process SEE -ErrorAction SilentlyContinue) {
    throw 'SEE Electrical acik. Kapatip tekrar calistirin (acik SEE eski DLL''i kilitler).'
}

$api = Join-Path $SeeKlasoru 'See.API.Manager.dll'
if (-not (Test-Path $api)) { throw "See.API.Manager.dll bulunamadi: $api" }

$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe'
$kaynak = Join-Path $PSScriptRoot 'AktifSeeKopru.cs'
New-Item -ItemType Directory -Force $hedef | Out-Null

& $csc /nologo /target:library /platform:x86 /optimize+ "/out:$dll" "/reference:$api" `
    /reference:System.Windows.Forms.dll /reference:System.Web.Extensions.dll /reference:System.Core.dll `
    $kaynak
if ($LASTEXITCODE -ne 0) { throw 'Derleme basarisiz.' }

$tamAd = [Reflection.AssemblyName]::GetAssemblyName($dll).FullName
$kod   = 'file:///' + ($dll -replace '\\', '/')

foreach ($g in '32', '64') {
    $r = "/reg:$g"
    Invoke-Reg @('add', $clsAna, '/ve', '/d', $sinif, '/f', $r)
    Invoke-Reg @('add', "$clsAna\ProgId", '/ve', '/d', $sinif, '/f', $r)
    Invoke-Reg @('add', "$clsAna\Implemented Categories\{62C8FE65-4EBB-45E7-B440-6E39B2CDBF29}", '/f', $r)
    $ip = "$clsAna\InprocServer32"
    Invoke-Reg @('add', $ip, '/ve', '/d', 'mscoree.dll', '/f', $r)
    Invoke-Reg @('add', $ip, '/v', 'ThreadingModel', '/d', 'Both', '/f', $r)
    Invoke-Reg @('add', $ip, '/v', 'Class', '/d', $sinif, '/f', $r)
    Invoke-Reg @('add', $ip, '/v', 'Assembly', '/d', $tamAd, '/f', $r)
    Invoke-Reg @('add', $ip, '/v', 'RuntimeVersion', '/d', 'v4.0.30319', '/f', $r)
    Invoke-Reg @('add', $ip, '/v', 'CodeBase', '/d', $kod, '/f', $r)
    Invoke-Reg @('add', $eklenti, '/ve', '/d', 'Aktif AI Tool SEE koprusu', '/f', $r)
}

Write-Host "Derlendi : $dll"
Write-Host "Kaydedildi: $clsid ($tamAd)"
Write-Host "Gunluk   : $(Join-Path $hedef 'gunluk.txt')"
