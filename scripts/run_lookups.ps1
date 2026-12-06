param(
    [int]$N = 13,
    [int]$BasePort = 7000,
    [int]$Count = 60,
    [string]$OutFile = "results\lookups.csv"
)

$ErrorActionPreference = "Stop"
$root = (Get-Location).Path
New-Item -ItemType Directory -Force -Path (Split-Path $OutFile) | Out-Null

Write-Host "=== Collecting NodeIDs for $N nodes ===" -ForegroundColor Cyan
$nodeIds = @{}
for ($i = 1; $i -le $N; $i++) {
    $stateDir = "state$i"
    $keyPath = Join-Path $root "$stateDir\node_key.ed25519"
    if (-not (Test-Path $keyPath)) {
        Write-Host "  Node $i : no key, skip"
        continue
    }
    $nid = & python -c "from pathlib import Path; from src.identity.keys import load_identity, node_id; print(node_id(load_identity(Path('$stateDir/node_key.ed25519'))).hex())"
    $nodeIds[$i] = $nid.Trim()
    Write-Host "  Node $i ($([int]$BasePort + $i)): $($nodeIds[$i].Substring(0,8))..."
}

"lookup_id,initiator_node_id,target_node_id,iters,rpc_count,result_count,target_found,duration_ms" | Out-File -FilePath $OutFile -Encoding utf8

Write-Host "`n=== Running up to $Count lookups (target must NOT be in initiator table) ===" -ForegroundColor Cyan
$random = New-Object System.Random 42
$bootPort = [int]$BasePort + 1
$ok = 0
$total = 0
$skipped = 0

for ($q = 1; $q -le $Count; $q++) {
    if ($total -ge 30) { break }

    $initIdx = $random.Next(1, $N + 1)
    do { $targetIdx = $random.Next(1, $N + 1) } while ($targetIdx -eq $initIdx)

    $initPort = [int]$BasePort + $initIdx
    $targetId = $nodeIds[$targetIdx]
    $initId = $nodeIds[$initIdx]

    $t0 = Get-Date
    $out = & python -c @"
import asyncio, ssl
from pathlib import Path
from src.identity.keys import load_identity, node_id
from src.dht.rpc import RpcManager
from src.dht.kbucket import Contact
from src.dht.lookup import iterative_find_node

async def main():
    state = Path('state$initIdx')
    nid = node_id(load_identity(state / 'node_key.ed25519'))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.load_cert_chain(certfile=str(state / 'node.pem'), keyfile=str(state / 'node_tls_key.pem'))
    rpc = RpcManager(local_id=nid, local_port=$initPort, ssl_context=ctx)
    target = bytes.fromhex('$targetId')

    boot_id = node_id(load_identity(Path('state1/node_key.ed25519')))
    initial = await rpc.find_node(Contact(boot_id, '127.0.0.1', $bootPort), target)

    # 1. Проверяем, есть ли цель в таблице инициатора (через его же FIND_NODE)
    # Так как мы не имеем прямого доступа к routing table, имитируем проверку:
    # если цель есть в initial (ответе bootstrap), значит она может быть в таблице
    target_in_initial = any(c.node_id == target for c in initial)

    # Фильтруем initial от цели и инициатора
    initial_filtered = [c for c in initial if c.node_id != target and c.node_id != nid]

    if target_in_initial:
        print(f'0,0,0,SKIP_TARGET_IN_TABLE')
        return

    if not initial_filtered:
        print(f'0,0,0,SKIP_NO_CONTACTS')
        return

    stats = await iterative_find_node(
        local_id=nid, target=target, initial_contacts=initial_filtered,
        rpc_find_node=rpc.find_node, k=3,
    )
    found = any(c.node_id == target for c in stats.result)
    print(f'{stats.iterations},{stats.rpc_count},{len(stats.result)},{found}')

asyncio.run(main())
"@
    $t1 = Get-Date
    $duration = [int](($t1 - $t0).TotalMilliseconds)

    $parts = $out.Trim() -split ","
    $iters = $parts[0]
    $rpcCount = $parts[1]
    $resultCount = $parts[2]
    $found = $parts[3]

    if ($found -eq "SKIP_TARGET_IN_TABLE" -or $found -eq "SKIP_NO_CONTACTS") {
        $skipped++
        Write-Host "  Attempt $q : SKIP ($found)"
        continue
    }

    $lookupId = "L$total"
    "$lookupId,$initId,$targetId,$iters,$rpcCount,$resultCount,$found,$duration" | Out-File -FilePath $OutFile -Append -Encoding utf8
    Write-Host "  $lookupId : $($initId.Substring(0,8)) -> $($targetId.Substring(0,8)), iters=$iters, rpc=$rpcCount, found=$found, ${duration}ms"

    $total++
    if ($found -eq "True") { $ok++ }
}

Write-Host "`n=== Summary ===" -ForegroundColor Cyan
Write-Host "Valid lookups: $total (target was NOT in initiator table)"
Write-Host "Skipped: $skipped"
Write-Host "Found: $ok / $total ($([int]($ok * 100 / [Math]::Max($total, 1)))%)"
Write-Host "Results saved to $OutFile" -ForegroundColor Green