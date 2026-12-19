# Autostart NOVA : bridge Go + cerveau + panel. Idempotent : ne lance chaque
# process que si son port est libre (8080 bridge, 47653 verrou brain, 8099 panel).
# Appele par la tache planifiee "NOVA" au logon.
$ErrorActionPreference = 'SilentlyContinue'
$py        = 'C:\Users\M12K\AppData\Local\Programs\Python\Python311\python.exe'
$bot       = 'C:\Users\M12K\wabot\novabot'
$bridgeDir = 'C:\Users\M12K\.claude\mcp-servers\lharries_whatsapp-mcp\whatsapp-bridge'
$log       = "$bot\logs"
New-Item -ItemType Directory -Force $log | Out-Null

function Test-PortFree($p) {
    -not (Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue)
}
function Test-BrainRunning {
    # Le verrou brain fait bind() sans listen() : invisible au check de port.
    # On detecte donc le process brain.py directement.
    [bool](Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match 'brain\.py' })
}

if (Test-PortFree 8080) {
    Start-Process "$bridgeDir\whatsapp-bridge.exe" -WorkingDirectory $bridgeDir -WindowStyle Hidden `
        -RedirectStandardOutput "$log\bridge.out.log" -RedirectStandardError "$log\bridge.err.log"
    Start-Sleep -Seconds 8
}
if (-not (Test-BrainRunning)) {
    Start-Process $py -ArgumentList '-u','brain.py' -WorkingDirectory $bot -WindowStyle Hidden `
        -RedirectStandardOutput "$log\brain.out.log" -RedirectStandardError "$log\brain.err.log"
}
if (Test-PortFree 8099) {
    Start-Process $py -ArgumentList 'panel.py' -WorkingDirectory $bot -WindowStyle Hidden `
        -RedirectStandardOutput "$log\panel.out.log" -RedirectStandardError "$log\panel.err.log"
}
