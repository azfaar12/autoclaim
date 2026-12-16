# Starts the FastAPI backend (8000) and Next.js (3000). Ctrl+C stops both.
$root = Split-Path $PSScriptRoot -Parent
$env:PYTHONUTF8 = "1"
$api = Start-Process -PassThru -NoNewWindow -WorkingDirectory "$root\backend" uv -ArgumentList "run","uvicorn","investigator.main:app","--host","127.0.0.1","--port","8000"
try { Set-Location $root; npm run dev } finally { if ($api -and -not $api.HasExited) { Stop-Process -Id $api.Id } }
