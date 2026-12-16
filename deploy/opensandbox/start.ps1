param(
    [string]$StorageRoot = '',
    [string]$HostStorageRoot = '',
    [string]$WorkspaceRoot = '',
    [string]$BuiltinSkillsRoot = '',
    [switch]$Recreate
)

$ErrorActionPreference = 'Stop'
$serverImage = 'sandbox-registry.cn-zhangjiakou.cr.aliyuncs.com/opensandbox/server:release-1.2.1'
$localConfig = Join-Path $PSScriptRoot 'config.local.toml'
$egressImage = 'sandbox-registry.cn-zhangjiakou.cr.aliyuncs.com/opensandbox/egress:release-1.2.1'
$execdImage = 'sandbox-registry.cn-zhangjiakou.cr.aliyuncs.com/opensandbox/execd:release-1.2.1'
$projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
if (-not $StorageRoot) { $StorageRoot = Join-Path $projectRoot '.chapterflow' }
$StorageRoot = [IO.Path]::GetFullPath($StorageRoot)
[IO.Directory]::CreateDirectory($StorageRoot) | Out-Null
if (-not $HostStorageRoot) {
    $storageDrive = [IO.Path]::GetPathRoot($StorageRoot)
    if ($storageDrive -notmatch '^[A-Za-z]:\\$') { throw 'Pass -HostStorageRoot for non-local storage.' }
    $storageRelative = $StorageRoot.Substring($storageDrive.Length).Replace('\', '/')
    $HostStorageRoot = '/run/desktop/mnt/host/' + $storageDrive.Substring(0, 1).ToLowerInvariant() + '/' + $storageRelative
}
if (-not $HostStorageRoot.StartsWith('/') -or -not $HostStorageRoot.Trim('/') -or $HostStorageRoot.Split('/') -contains '..') {
    throw 'HostStorageRoot must be an absolute Docker host path without traversal.'
}
$HostStorageRoot = $HostStorageRoot.TrimEnd('/')

# Read only path configuration, never export model keys or provider settings.
$python = Join-Path $projectRoot '.conda/python.exe'
if (-not (Test-Path -LiteralPath $python)) { $python = (Get-Command python -ErrorAction Stop).Source }
Push-Location $projectRoot
try {
    $resourceDefaults = (& $python -c 'import json; from chapterflow.config.loader import load_config; from chapterflow.agent.skills import BUILTIN_SKILLS_DIR; print(json.dumps(dict(workspace=str(load_config().workspace_path), builtin=str(BUILTIN_SKILLS_DIR))))') | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0) { throw 'Cannot load Skill/Memory paths from ChapterFlow.' }
} finally { Pop-Location }
if (-not $WorkspaceRoot) { $WorkspaceRoot = $resourceDefaults.workspace }
if (-not $BuiltinSkillsRoot) { $BuiltinSkillsRoot = $resourceDefaults.builtin }
$WorkspaceRoot = [IO.Path]::GetFullPath($WorkspaceRoot)
$BuiltinSkillsRoot = [IO.Path]::GetFullPath($BuiltinSkillsRoot)
$mountRoots = @(@{ Source = $StorageRoot; Target = $HostStorageRoot; ReadOnly = $false })
foreach ($resourceRoot in @((Join-Path $WorkspaceRoot 'skills'), (Join-Path $WorkspaceRoot 'memory'), $BuiltinSkillsRoot)) {
    [IO.Directory]::CreateDirectory($resourceRoot) | Out-Null
    $resourceDrive = [IO.Path]::GetPathRoot($resourceRoot)
    if ($resourceDrive -notmatch '^[A-Za-z]:\\$') { throw 'Skill and Memory paths must use a local drive on Docker Desktop.' }
    $resourceRelative = $resourceRoot.Substring($resourceDrive.Length).Replace('\', '/')
    $resourceHostPath = '/run/desktop/mnt/host/' + $resourceDrive.Substring(0, 1).ToLowerInvariant() + '/' + $resourceRelative
    $mountRoots += @{ Source = $resourceRoot; Target = $resourceHostPath; ReadOnly = $true }
}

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
$configuration = Get-Content -LiteralPath $localConfig -Raw
$allowedStorage = 'allowed_host_paths = ' + (ConvertTo-Json -InputObject @($mountRoots.Target | Select-Object -Unique) -Compress)
$configuration = [regex]::Replace($configuration, '(?m)^allowed_host_paths\s*=.*$', [System.Text.RegularExpressions.MatchEvaluator]{ param($match) $allowedStorage })
[IO.File]::WriteAllText($localConfig, $configuration)

$existingContainer = & docker container ls -a --filter 'name=^/opensandbox-server$' --format '{{.ID}}'
if ($LASTEXITCODE -ne 0) { throw 'Cannot connect to Docker Desktop.' }
if ($existingContainer) {
    $component = & docker inspect opensandbox-server --format '{{index .Config.Labels "nanobot.component"}}'
    if ($component -ne 'opensandbox-server') { throw 'The container name is already used by another deployment.' }
    if ($Recreate) {
        # Only replace the labelled management container; its named state volume and books remain.
        & docker stop opensandbox-server
        if ($LASTEXITCODE -ne 0) { throw 'Cannot stop the managed OpenSandbox service.' }
        & docker rm opensandbox-server
        if ($LASTEXITCODE -ne 0) { throw 'Cannot replace the managed OpenSandbox service.' }
    } else {
        $mounts = (& docker inspect opensandbox-server --format '{{json .Mounts}}') | ConvertFrom-Json
        foreach ($requiredMount in $mountRoots) {
            if (-not ($mounts | Where-Object { $_.Destination -eq $requiredMount.Target -and $_.RW -eq (-not $requiredMount.ReadOnly) })) {
                throw 'Existing service is missing the configured book or Skill/Memory mount. Run deploy/opensandbox/start.ps1 -Recreate; books and the state volume are retained.'
            }
        }
        & docker start opensandbox-server
        if ($LASTEXITCODE -ne 0) { throw 'Cannot start opensandbox-server.' }
        Wait-OpenSandbox
        return
    }
}

$dockerArguments = @(
    'run', '-d', '--name', 'opensandbox-server', '--restart', 'unless-stopped',
    '--label', 'nanobot.component=opensandbox-server',
    '--network', 'bridge', '--cpus', '1', '--memory', '512m', '--pids-limit', '256',
    '-p', '127.0.0.1:8090:8090',
    '--mount', 'type=bind,source=/var/run/docker.sock,target=/var/run/docker.sock',
    '--mount', "type=bind,source=$localConfig,target=/etc/opensandbox/config.toml,readonly",
    '--mount', 'type=volume,source=nanobot-opensandbox-data,target=/root/.opensandbox'
)
foreach ($mountRoot in $mountRoots) {
    $mountOption = "type=bind,source=$($mountRoot.Source),target=$($mountRoot.Target)"
    if ($mountRoot.ReadOnly) { $mountOption += ',readonly' }
    $dockerArguments += @('--mount', $mountOption)
}
$dockerArguments += $serverImage
& docker @dockerArguments
if ($LASTEXITCODE -ne 0) { throw 'OpenSandbox deployment failed.' }
Wait-OpenSandbox
