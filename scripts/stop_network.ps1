$pidsFile = "scripts\network_pids.txt"
if (Test-Path $pidsFile) {
    Get-Content $pidsFile | ForEach-Object {
        $parts = $_ -split " "
        $procId = $parts[0]
        try {
            Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
            Write-Host "Остановлен PID $procId"
        } catch {}
    }
    Remove-Item $pidsFile
} else {
    Write-Host "Файл $pidsFile не найден. Останавливаем все python-процессы..."
    Get-Process python -ErrorAction SilentlyContinue | Stop-Process -Force
}
Write-Host "Готово." -ForegroundColor Green