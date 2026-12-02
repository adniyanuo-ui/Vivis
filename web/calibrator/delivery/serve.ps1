# Static loopback launcher only. No USB, register, conversion or network proxy API.
param([ValidateRange(1024,65535)][int]$Port = 18765)
$ErrorActionPreference = 'Stop'
$htmlPath = Join-Path $PSScriptRoot '标定工具.html'
if (-not (Test-Path -LiteralPath $htmlPath)) { throw '标定工具.html missing; extract the entire ZIP first.' }
$pageBytes = [System.IO.File]::ReadAllBytes($htmlPath)
$listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
try {
    $listener.Start()
    $url = "http://127.0.0.1:$Port/"
    Write-Host "Local calibration page: $url"
    Write-Host 'Open with desktop Edge/Chrome. Keep this window open; Ctrl+C closes the local static server.'
    Start-Process $url
    while ($true) {
        $client = $listener.AcceptTcpClient()
        try {
            $stream = $client.GetStream(); $stream.ReadTimeout = 3000; $stream.WriteTimeout = 3000
            $header = [System.Collections.Generic.List[byte]]::new()
            while ($header.Count -lt 8192) {
                $one = $stream.ReadByte(); if ($one -lt 0) { break }; $header.Add([byte]$one)
                if ($header.Count -ge 4 -and [System.Text.Encoding]::ASCII.GetString($header.ToArray()).EndsWith("`r`n`r`n")) { break }
            }
            $request = [System.Text.Encoding]::ASCII.GetString($header.ToArray())
            if ($request -match '^GET / HTTP/1\.[01]\r\n') { $body = $pageBytes; $status = '200 OK'; $type = 'text/html; charset=utf-8' }
            else { $body = [System.Text.Encoding]::UTF8.GetBytes('Not found'); $status = '404 Not Found'; $type = 'text/plain' }
            $response = "HTTP/1.1 $status`r`nContent-Type: $type`r`nContent-Length: $($body.Length)`r`nConnection: close`r`nCache-Control: no-store`r`nX-Content-Type-Options: nosniff`r`n`r`n"
            $headBytes = [System.Text.Encoding]::ASCII.GetBytes($response)
            $stream.Write($headBytes, 0, $headBytes.Length); $stream.Write($body, 0, $body.Length)
        } catch { Write-Host "Request closed: $($_.Exception.Message)" }
        finally { $client.Close() }
    }
} finally { $listener.Stop() }
