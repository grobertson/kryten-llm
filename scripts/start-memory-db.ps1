# Ensure the Kryten memory database (PG17 + pgvector in the kryten-pg WSL distro)
# is running and reachable from Windows. A hidden, lock-guarded WSL client keeps
# the distro alive after this script exits. Idempotent — run before the service
# or a `memory seed` job, especially after a Windows reboot.
#
#   ./scripts/start-memory-db.ps1
$ErrorActionPreference = "Stop"

Write-Host "Starting Postgres in the kryten-pg distro ..."
$startInfo = [System.Diagnostics.ProcessStartInfo]::new()
$startInfo.FileName = "wsl.exe"
$startInfo.UseShellExecute = $false
$startInfo.CreateNoWindow = $true
@(
    "-d",
    "kryten-pg",
    "-u",
    "root",
    "--",
    "sh",
    "-lc",
    "/usr/local/bin/start-kryten-pg.sh >/dev/null 2>&1 || pg_isready -q -h /run/postgresql -p 5432; exec flock -n /run/kryten-pg.keepalive.lock tail -f /dev/null"
) | ForEach-Object { [void]$startInfo.ArgumentList.Add($_) }
[void][System.Diagnostics.Process]::Start($startInfo)

# Verify reachability from Windows using the configured DSN.
# Make sure the DSN is in this process env for the reachability check.
if (-not $env:KRYTEN_MEMORY_DSN) {
    $env:KRYTEN_MEMORY_DSN = [Environment]::GetEnvironmentVariable("KRYTEN_MEMORY_DSN", "User")
}
if (-not $env:KRYTEN_MEMORY_DSN) {
    Write-Warning "KRYTEN_MEMORY_DSN is not set; cannot verify. See docs/wsl-alpine-pgvector-setup.md."
    exit 1
}

$py = Join-Path $PSScriptRoot "..\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
$probe = @'
import asyncio
import os

import asyncpg


async def wait_until_ready() -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 30
    while True:
        try:
            connection = await asyncpg.connect(os.environ["KRYTEN_MEMORY_DSN"], timeout=5)
            await connection.close()
            print("Kryten memory DB is up and reachable.")
            return
        except OSError:
            if loop.time() >= deadline:
                raise
            await asyncio.sleep(0.5)


asyncio.run(wait_until_ready())
'@
& $py -c $probe
if ($LASTEXITCODE -ne 0) {
    throw "Kryten memory DB did not become reachable within 30 seconds."
}
