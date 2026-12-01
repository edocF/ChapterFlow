$ErrorActionPreference = 'Stop'
$serverImage = 'sandbox-registry.cn-zhangjiakou.cr.aliyuncs.com/opensandbox/server:release-1.2.1'
$localConfig = Join-Path $PSScriptRoot 'config.local.toml'
$egressImage = 'sandbox-registry.cn-zhangjiakou.cr.aliyuncs.com/opensandbox/egress:release-1.2.1'
$execdImage = 'sandbox-registry.cn-zhangjiakou.cr.aliyuncs.com/opensandbox/execd:release-1.2.1'

& docker build -t nanobot-sandbox:lesson6-v1 $PSScriptRoot
if ($LASTEXITCODE -ne 0) { throw 'Cannot build the ordinary-user task image.' }
foreach ($requiredImage in @($serverImage, $egressImage, $execdImage)) {
    & docker image inspect $requiredImage --format '{{.Id}}' 2>$null
    if ($LASTEXITCODE -ne 0) {
        & docker pull $requiredImage
        if ($LASTEXITCODE -ne 0) { throw 'Cannot download a required OpenSandbox image.' }
    }
}

function Wait-OpenSandbox {
    $deadline = [DateTime]::UtcNow.AddSeconds(60)
    do {
        try {
            $response = Invoke-WebRequest 'http://127.0.0.1:8090/health' -UseBasicParsing -TimeoutSec 2
            if ($response.StatusCode -eq 200) { Write-Host 'OpenSandbox ready: http://127.0.0.1:8090'; return }
        } catch { }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $deadline)
    throw 'OpenSandbox did not become healthy. Read docker logs opensandbox-server.'
}

if (-not (Test-Path -LiteralPath $localConfig)) {
    $randomBytes = New-Object byte[] 32
    $generator = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($randomBytes) } finally { $generator.Dispose() }
    $apiKey = [BitConverter]::ToString($randomBytes).Replace('-', '').ToLowerInvariant()
    $template = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'config.example.toml') -Raw
    [IO.File]::WriteAllText($localConfig, $template.Replace('GENERATE_LOCAL_KEY', $apiKey))
}

$existingContainer = & docker container ls -a --filter 'name=^/opensandbox-server$' --format '{{.ID}}'
if ($LASTEXITCODE -ne 0) { throw 'Cannot connect to Docker Desktop.' }
if ($existingContainer) {
    $component = & docker inspect opensandbox-server --format '{{index .Config.Labels "nanobot.component"}}'
    if ($component -ne 'opensandbox-server') { throw 'The container name is already used by another deployment.' }
    & docker start opensandbox-server
    if ($LASTEXITCODE -ne 0) { throw 'Cannot start opensandbox-server.' }
    Wait-OpenSandbox
    return
}

$dockerArguments = @(
    'run', '-d', '--name', 'opensandbox-server', '--restart', 'unless-stopped',
    '--label', 'nanobot.component=opensandbox-server',
    '--network', 'bridge', '--cpus', '1', '--memory', '512m', '--pids-limit', '256',
    '-p', '127.0.0.1:8090:8090',
    '--mount', 'type=bind,source=/var/run/docker.sock,target=/var/run/docker.sock',
    '--mount', "type=bind,source=$localConfig,target=/etc/opensandbox/config.toml,readonly",
    '--mount', 'type=volume,source=nanobot-opensandbox-data,target=/root/.opensandbox',
    $serverImage
)
& docker @dockerArguments
if ($LASTEXITCODE -ne 0) { throw 'OpenSandbox deployment failed.' }
Wait-OpenSandbox
