[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$workDir = (Get-Location).Path
$zipPath = Join-Path $workDir "browser-use-main.zip"
$extractTemp = Join-Path $workDir "temp_extract"
$targetDir = Join-Path $workDir "browser-use-engine"

if (-not (Test-Path $targetDir)) {
    New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
}

Write-Host "Target directory: $targetDir"
Write-Host "Downloading browser-use repository from GitHub..."
$url = "https://github.com/browser-use/browser-use/archive/refs/heads/main.zip"
Invoke-WebRequest -Uri $url -OutFile $zipPath

Write-Host "Extracting archive..."
Expand-Archive -Path $zipPath -DestinationPath $extractTemp -Force

$extractedFolder = Get-ChildItem -Path $extractTemp | Where-Object { $_.PSIsContainer } | Select-Object -First 1
if ($extractedFolder) {
    Copy-Item -Path "$($extractedFolder.FullName)\*" -Destination $targetDir -Recurse -Force
}

Write-Host "Cleaning up temporary files..."
Remove-Item -Path $zipPath -Force -ErrorAction SilentlyContinue
Remove-Item -Path $extractTemp -Recurse -Force -ErrorAction SilentlyContinue

Write-Host "SUCCESS: browser-use-engine has been downloaded and extracted successfully."
