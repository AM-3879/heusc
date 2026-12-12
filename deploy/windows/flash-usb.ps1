# Write the HEUSC live ISO to a USB stick from Windows, without Rufus.
#
#   powershell -ExecutionPolicy Bypass -File flash-usb.ps1 -Iso <path> -Serial <disk serial> -Force
#
# Why this exists: Rufus is a GUI and has no scriptable interface. Writing the
# image byte-for-byte to the physical drive is exactly what its "DD mode" does,
# and it is the only mode that reproduces a hybrid ISO correctly.
#
# It refuses to run unless the target is a USB disk that matches the serial you
# pass, so a wrong disk number from a stale listing cannot destroy a real drive.
#
# After it finishes, Windows may offer to format the stick because it can no
# longer read a FAT/NTFS volume on it. DECLINE. The bootable ISO partitions are
# there; formatting them destroys the image.

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Iso,
    [Parameter(Mandatory = $true)][string]$Serial,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$log = Join-Path $env:TEMP 'heusc-flash.log'
Start-Transcript -Path $log -Force | Out-Null

try {
    if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run this elevated: raw device writes need administrator rights.'
    }

    $isoPath = (Resolve-Path -LiteralPath $Iso).Path
    $isoInfo = Get-Item -LiteralPath $isoPath
    if ($isoInfo.Length -lt 512MB) {
        throw "Refusing: $isoPath is only $([math]::Round($isoInfo.Length/1MB,1)) MB, that is not the image."
    }

    $disk = Get-Disk | Where-Object { $_.BusType -eq 'USB' -and $_.SerialNumber -eq $Serial }
    if (-not $disk) { throw "No USB disk with serial $Serial. Re-check with: Get-Disk | Format-Table Number,FriendlyName,SerialNumber,BusType" }
    if ($disk.IsSystem -or $disk.IsBoot) { throw "Refusing: disk $($disk.Number) is the running system." }

    $n = $disk.Number
    Write-Host ("Target : disk {0}  {1}  {2} GB  ({3})" -f $n, $disk.FriendlyName, [math]::Round($disk.Size / 1GB, 1), $disk.SerialNumber)
    Write-Host ("Image  : {0}  {1} MB" -f $isoInfo.Name, [math]::Round($isoInfo.Length / 1MB, 1))

    if (-not $Force) {
        Write-Host 'Dry run. Pass -Force to erase the disk and write the image.'
        return
    }

    Write-Host 'Removing volumes and partition table...'
    Get-Partition -DiskNumber $n -ErrorAction SilentlyContinue | ForEach-Object {
        if ($_.DriveLetter) {
            Remove-PartitionAccessPath -DiskNumber $n -PartitionNumber $_.PartitionNumber `
                -AccessPath "$($_.DriveLetter):" -ErrorAction SilentlyContinue
        }
    }
    Clear-Disk -Number $n -RemoveData -RemoveOEM -Confirm:$false
    Update-HostStorageCache

    $device = "\\.\PhysicalDrive$n"
    $dst = $null
    for ($attempt = 0; $attempt -lt 15 -and -not $dst; $attempt++) {
        try {
            $dst = [System.IO.File]::Open($device, [System.IO.FileMode]::Open,
                [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
        } catch {
            Start-Sleep -Seconds 1
        }
    }
    if (-not $dst) { throw "Could not open $device for writing. Replug the stick and try again." }

    $src = [System.IO.File]::OpenRead($isoPath)
    try {
        $size = 4MB
        $buffer = New-Object byte[] $size
        $written = 0
        $nextMark = 0
        while (($read = $src.Read($buffer, 0, $buffer.Length)) -gt 0) {
            $dst.Write($buffer, 0, $read)
            $written += $read
            if ($written -ge $nextMark) {
                Write-Host ("  {0,7:N1} / {1:N1} MB" -f ($written / 1MB), ($isoInfo.Length / 1MB))
                $nextMark = $written + 64MB
            }
        }
        $dst.Flush($true)
    } finally {
        $src.Dispose()
        $dst.Dispose()
    }

    Write-Host 'Flushed. Done - remove the stick and boot it.'
    Write-Host 'If Windows offers to format it now, choose Cancel.'
}
finally {
    Stop-Transcript | Out-Null
}
