$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
function New-Secret {
  $bytes = New-Object byte[] 32
  $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
  try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
  return (-join ($bytes | ForEach-Object { $_.ToString('x2') }))
}
if (!(Test-Path .env)) {
  $lines = @("MYSQL_PASSWORD=$(New-Secret)","MYSQL_ROOT_PASSWORD=$(New-Secret)","JWT_SECRET=$(New-Secret)")
  [IO.File]::WriteAllLines((Join-Path $PSScriptRoot '.env'),$lines,(New-Object Text.UTF8Encoding($false)))
}
docker compose up -d --build --wait
if ($LASTEXITCODE -ne 0) { throw 'Docker startup failed. Run docker compose logs --tail 80' }
Write-Host 'RailSlot: http://localhost:5174 | Swagger: http://localhost:8003/docs'
docker compose ps
