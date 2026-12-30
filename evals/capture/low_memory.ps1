# Low-memory capture on the Android emulator (Google APIs image, userdebug, so `adb root` works).
# Opens a few apps, then fills RAM with a tmpfs in steps until lmkd kills apps, saves logcat and
# cleans up. Made the case evals/cases/simulator_medium_phone_api_37_6_low_memory.txt.
#
# Run from Windows PowerShell 5.1 or later, with adb on the PATH:
#   powershell -ExecutionPolicy Bypass -File low_memory.ps1 -OutFile <path>\cap.txt
# Ctrl+C at any time still captures the log and removes the tmpfs (finally block).
#
# Commands for the device are passed to `adb shell` as one string without inner double quotes:
# Windows PowerShell 5.1 drops those, and the device shell then misreads the command.
# Review the capture against tests/fixtures/README.md before committing it.

param(
    [string]$OutFile = '.\cap.txt',
    # Apps opened first, so lmkd has background processes to kill; a missing one is skipped.
    [string[]]$Apps = @('com.android.contacts', 'com.android.deskclock', 'com.android.calendar',
                        'com.android.camera2', 'com.android.documentsui', 'com.android.messaging'),
    [int]$StepMB = 200,        # size of one fill step
    [int]$MaxSteps = 30,       # upper limit of steps
    [int]$TargetKills = 3,     # stop after this many lowmemorykiller kills
    [int]$MinAvailMB = 150     # stop when MemAvailable falls below this (safety)
)

function Get-AvailMB {
    $line = adb shell grep MemAvailable /proc/meminfo
    if ($line -match '(\d+)\s*kB') { return [int]($Matches[1] / 1024) }
    return -1
}

function Get-Kills {
    return @(adb shell logcat -d | Select-String 'lowmemorykiller: Kill').Count
}

# 1. Root and RAM check
adb root | Out-Null
adb wait-for-device
Start-Sleep 2
$id = adb shell id
if ($id -notmatch 'uid=0\(root\)') { Write-Error "adb is not root: $id"; exit 1 }
adb shell grep -e MemTotal -e MemAvailable -e SwapTotal /proc/meminfo

# 2. Open apps; Settings stays on screen (a frozen background app is what lmkd kills first)
foreach ($p in $Apps) {
    adb shell monkey -p $p -c android.intent.category.LAUNCHER 1 2>&1 | Out-Null
    Start-Sleep 2
}
adb shell am start -a android.settings.SETTINGS | Out-Null
Start-Sleep 3

# 3. Clear the log, mount the tmpfs (fallback mount point if the first fails)
adb logcat -c
$dir = $null
foreach ($d in '/data/local/tmp/memhog', '/mnt/memhog') {
    $r = adb shell "mkdir -p $d && mount -t tmpfs -o size=6g tmpfs $d && echo MOUNTED"
    if ($r -match 'MOUNTED') { $dir = $d; break }
}
if (-not $dir) { Write-Error 'could not mount a tmpfs'; exit 1 }
"tmpfs mounted at $dir"

try {
    # 4. Fill in steps until enough kills or too little memory is left
    foreach ($i in 1..$MaxSteps) {
        adb shell "dd if=/dev/zero of=$dir/f$i bs=1m count=$StepMB 2>/dev/null"
        $avail = Get-AvailMB
        $kills = Get-Kills
        "step $i  filled $($i * $StepMB) MB  MemAvailable $avail MB  kills $kills"
        if ($kills -ge $TargetKills) { 'enough kills, stopping'; break }
        if ($avail -ge 0 -and $avail -lt $MinAvailMB) { 'memory nearly exhausted, stopping'; break }
        Start-Sleep 2
    }
    # 5. Let the restarts and 'has died' lines be logged
    Start-Sleep 5
}
finally {
    # Capture first, then undo. Saved on the device and pulled, so the file stays UTF-8.
    adb shell 'logcat -d -v threadtime > /data/local/tmp/cap.txt'
    adb shell "rm -f $dir/f*; umount $dir"
    'after cleanup:'
    adb shell grep MemAvailable /proc/meminfo
    adb pull /data/local/tmp/cap.txt $OutFile
    "saved to $OutFile"
}
