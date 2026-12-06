param(
    [int]$N = 13,
    [int]$BasePort = 7000,
    [string]$OutFile = "results\failures.csv"
)

$ErrorActionPreference = "Stop"
$root = (Get-Location).Path
New-Item -ItemType Directory -Force -Path (Split-Path $OutFile) | Out-Null

"failure_type,iteration,node_stopped,recovery_time_ms,success,details" | Out-File -FilePath $OutFile -Encoding utf8

Write-Host "=== Collecting NodeIDs ===" -ForegroundColor Cyan
$nodeIds = @{}
for ($i = 1; $i -le $N; $i++) {
    $stateDir = "state$i"
    $nid = & python -c "from pathlib import Path; from src.identity.keys import load_identity, node_id; print(node_id(load_identity(Path('$stateDir/node_key.ed25519'))).hex())"
    $nodeIds[$i] = $nid.Trim()
    Write-Host "  Node ${i} : $($nodeIds[$i].Substring(0,8))..."
}

$pidMap = @{}
$pidsFile = "scripts\network_pids.txt"
if (Test-Path $pidsFile) {
    Get-Content $pidsFile | ForEach-Object {
        $parts = $_ -split " "
        $procId = [int]$parts[0]
        $port = [int]$parts[1]
        $idx = $port - $BasePort
        $pidMap[$idx] = $procId
    }
} else {
    Write-Host "ERROR: $pidsFile not found. Start network first." -ForegroundColor Red
    exit 1
}

$bootPort = [int]$BasePort + 1

Write-Host "`n=== Test 1: Replica failure (5 iterations) ===" -ForegroundColor Cyan
for ($i = 1; $i -le 5; $i++) {
    $storeIdx = (Get-Random -Minimum 2 -Maximum ($N + 1))
    $holderToKill = (Get-Random -Minimum 2 -Maximum ($N + 1))
    $storePort = [int]$BasePort + $storeIdx

    $setup = & python -c @'
import asyncio, ssl, sys
from pathlib import Path
from src.identity.keys import load_identity, node_id
from src.dht.record import make_record
from src.dht.rpc import RpcManager
from src.dht.kbucket import Contact

async def main():
    store_idx = int(sys.argv[1])
    store_port = int(sys.argv[2])
    seq = int(sys.argv[3])
    boot_port = int(sys.argv[4])

    state = Path(f'state{store_idx}')
    key = load_identity(state / 'node_key.ed25519')
    nid = node_id(key)
    rec = make_record(key, [f'127.0.0.1:{store_port}'], sequence_number=seq)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.load_cert_chain(certfile=str(state / 'node.pem'), keyfile=str(state / 'node_tls_key.pem'))
    rpc = RpcManager(local_id=nid, local_port=store_port, ssl_context=ctx)
    boot_id = node_id(load_identity(Path('state1/node_key.ed25519')))
    contacts = await rpc.find_node(Contact(boot_id, '127.0.0.1', boot_port), rec.record_key())
    ok_count = 0
    for c in contacts[:3]:
        try:
            if await rpc.store(c, rec.to_bytes()):
                ok_count += 1
        except: pass
    print(f'{ok_count}')

asyncio.run(main())
'@ $storeIdx $storePort $i $bootPort

    $t0 = Get-Date
    $killPid = $pidMap[$holderToKill]
    try {
        Stop-Process -Id $killPid -Force -ErrorAction SilentlyContinue
    } catch {}
    Start-Sleep -Seconds 1

    $find = & python -c @'
import asyncio, ssl, sys
from pathlib import Path
from src.identity.keys import load_identity, node_id
from src.dht.record import make_record
from src.dht.rpc import RpcManager
from src.dht.kbucket import Contact

async def main():
    store_idx = int(sys.argv[1])
    store_port = int(sys.argv[2])
    seq = int(sys.argv[3])
    boot_port = int(sys.argv[4])

    state = Path(f'state{store_idx}')
    key = load_identity(state / 'node_key.ed25519')
    nid = node_id(key)
    rec = make_record(key, [f'127.0.0.1:{store_port}'], sequence_number=seq)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.load_cert_chain(certfile=str(state / 'node.pem'), keyfile=str(state / 'node_tls_key.pem'))
    rpc = RpcManager(local_id=nid, local_port=store_port, ssl_context=ctx)
    boot_id = node_id(load_identity(Path('state1/node_key.ed25519')))
    contacts = await rpc.find_node(Contact(boot_id, '127.0.0.1', boot_port), rec.record_key())
    found = False
    for c in contacts[:3]:
        try:
            kind, val = await rpc.find_value(c, rec.record_key())
            if kind == 'record' and val.node_id == nid:
                found = True
                break
        except: pass
    print(f'{found}')

asyncio.run(main())
'@ $storeIdx $storePort $i $bootPort
    $t1 = Get-Date
    $recovery = [int](($t1 - $t0).TotalMilliseconds)
    $success = $find.Trim()

    "replica_failure,$i,$holderToKill,$recovery,$success,setup_ok=$($setup.Trim())" | Out-File -FilePath $OutFile -Append -Encoding utf8
    Write-Host "  Replica ${i}: killed node $holderToKill, recovery=${recovery}ms, found=$success"
}

Write-Host "`n=== Test 2: Relay failure (5 iterations) ===" -ForegroundColor Cyan
for ($i = 1; $i -le 5; $i++) {
    $initIdx = 2
    $destIdx = $N
    $initPort = [int]$BasePort + $initIdx
    $destId = $nodeIds[$destIdx]

    $t0 = Get-Date
    $msgResult = & python -c @'
import asyncio, ssl, uuid, sys
from pathlib import Path
from src.identity.keys import load_identity, node_id
from src.dht.rpc import RpcManager
from src.dht.kbucket import Contact
from src.tunnel.manager import new_tunnel
import cbor2

async def main():
    init_idx = int(sys.argv[1])
    init_port = int(sys.argv[2])
    dest_hex = sys.argv[3]
    boot_port = int(sys.argv[4])

    state = Path(f'state{init_idx}')
    key = load_identity(state / 'node_key.ed25519')
    nid = node_id(key)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.load_cert_chain(certfile=str(state / 'node.pem'), keyfile=str(state / 'node_tls_key.pem'))
    rpc = RpcManager(local_id=nid, local_port=init_port, ssl_context=ctx)
    target = bytes.fromhex(dest_hex)

    boot_id = node_id(load_identity(Path('state1/node_key.ed25519')))
    contacts = await rpc.find_node(Contact(boot_id, '127.0.0.1', boot_port), target)

    t = new_tunnel(nid, target, contacts, min_relays=2, max_relays=3)
    if t is None:
        print('build_failed')
        return

    full_path = [{'id': c.node_id.hex(), 'host': c.host, 'port': c.port} for c in t.path]
    full_path.append({'id': target.hex(), 'host': '0.0.0.0', 'port': 0})
    req = {'tunnel_id': t.tunnel_id, 'path': full_path[:-1], 'index': 0, 'destination_id': target}
    ok = await rpc.tunnel_build(t.path[0], req)
    if not ok:
        print('build_failed')
        return

    payload = cbor2.dumps({'message_id': uuid.uuid4().bytes, 'text': 'test'}, canonical=True)
    sent1 = await rpc.tunnel_data(t.path[0], t.tunnel_id, payload)
    print(f'{sent1}')
    print(f'RELAY_TO_KILL={t.path[0].node_id.hex()}')

asyncio.run(main())
'@ $initIdx $initPort $destId $bootPort
    $parts = $msgResult.Trim() -split "`n"
    $sent1 = $parts[0]
    $relayInfo = ($parts | Where-Object { $_ -like "RELAY_TO_KILL=*" }) -replace "RELAY_TO_KILL=", ""

    $relayIdx = 0
    for ($j = 1; $j -le $N; $j++) {
        if ($nodeIds[$j] -eq $relayInfo) { $relayIdx = $j; break }
    }

    if ($relayIdx -gt 0 -and $pidMap[$relayIdx]) {
        Stop-Process -Id $pidMap[$relayIdx] -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 1

    $msgResult2 = & python -c @'
import asyncio, ssl, uuid, sys
from pathlib import Path
from src.identity.keys import load_identity, node_id
from src.dht.rpc import RpcManager
from src.dht.kbucket import Contact
from src.tunnel.manager import new_tunnel
import cbor2

async def main():
    init_idx = int(sys.argv[1])
    init_port = int(sys.argv[2])
    dest_hex = sys.argv[3]
    boot_port = int(sys.argv[4])

    state = Path(f'state{init_idx}')
    key = load_identity(state / 'node_key.ed25519')
    nid = node_id(key)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.load_cert_chain(certfile=str(state / 'node.pem'), keyfile=str(state / 'node_tls_key.pem'))
    rpc = RpcManager(local_id=nid, local_port=init_port, ssl_context=ctx)
    target = bytes.fromhex(dest_hex)

    boot_id = node_id(load_identity(Path('state1/node_key.ed25519')))
    contacts = await rpc.find_node(Contact(boot_id, '127.0.0.1', boot_port), target)

    t = new_tunnel(nid, target, contacts, min_relays=2, max_relays=3)
    if t is None:
        print('False')
        return

    full_path = [{'id': c.node_id.hex(), 'host': c.host, 'port': c.port} for c in t.path]
    full_path.append({'id': target.hex(), 'host': '0.0.0.0', 'port': 0})
    req = {'tunnel_id': t.tunnel_id, 'path': full_path[:-1], 'index': 0, 'destination_id': target}
    ok = await rpc.tunnel_build(t.path[0], req)
    if not ok:
        print('False')
        return

    payload = cbor2.dumps({'message_id': uuid.uuid4().bytes, 'text': 'test'}, canonical=True)
    sent = await rpc.tunnel_data(t.path[0], t.tunnel_id, payload)
    print(f'{sent}')

asyncio.run(main())
'@ $initIdx $initPort $destId $bootPort
    $t1 = Get-Date
    $recovery = [int](($t1 - $t0).TotalMilliseconds)
    $success = $msgResult2.Trim()

    "relay_failure,$i,$relayIdx,$recovery,$success,initial=$sent1" | Out-File -FilePath $OutFile -Append -Encoding utf8
    Write-Host "  Relay ${i}: killed node $relayIdx, recovery=${recovery}ms, success=$success"
}

Write-Host "`n=== Test 3: Bootstrap shutdown ===" -ForegroundColor Cyan
$t0 = Get-Date
Stop-Process -Id $pidMap[1] -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2

$initIdx = 2
$initPort = [int]$BasePort + $initIdx
$targetId = $nodeIds[10]

$lookupResult = & python -c @'
import asyncio, ssl, sys
from pathlib import Path
from src.identity.keys import load_identity, node_id
from src.dht.rpc import RpcManager
from src.dht.kbucket import Contact
from src.dht.lookup import iterative_find_node

async def main():
    init_idx = int(sys.argv[1])
    init_port = int(sys.argv[2])
    target_hex = sys.argv[3]

    state = Path(f'state{init_idx}')
    nid = node_id(load_identity(state / 'node_key.ed25519'))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.load_cert_chain(certfile=str(state / 'node.pem'), keyfile=str(state / 'node_tls_key.pem'))
    rpc = RpcManager(local_id=nid, local_port=init_port, ssl_context=ctx)
    target = bytes.fromhex(target_hex)

    try:
        node3_id = node_id(load_identity(Path('state3/node_key.ed25519')))
        initial = await rpc.find_node(Contact(node3_id, '127.0.0.1', 7003), target)
    except Exception as e:
        print(f'FAIL: {e}')
        return

    stats = await iterative_find_node(
        local_id=nid, target=target, initial_contacts=initial,
        rpc_find_node=rpc.find_node, k=3,
    )
    found = any(c.node_id == target for c in stats.result)
    print(f'{found}')

asyncio.run(main())
'@ $initIdx $initPort $targetId
$t1 = Get-Date
$recovery = [int](($t1 - $t0).TotalMilliseconds)
$success = $lookupResult.Trim()

"bootstrap_failure,1,1,$recovery,$success,lookup_after_bootstrap_down" | Out-File -FilePath $OutFile -Append -Encoding utf8
Write-Host "  Bootstrap: killed node 1, lookup=${recovery}ms, success=$success"

Write-Host "`n=== Summary ===" -ForegroundColor Cyan
Write-Host "Results saved to $OutFile" -ForegroundColor Green
Get-Content $OutFile | ForEach-Object { Write-Host "  $_" }