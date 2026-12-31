# Clean-log capture on the Android emulator (Google APIs image, userdebug, so `adb root` works).
# Stops the NFC restart loop, uses the device normally for a minute and saves logcat: a log with
# no real problem. Made the case evals/cases/simulator_medium_phone_api_37_7_clean.txt, and
# tests/fixtures/clean.log was cut from it.
#
# Run from Windows PowerShell 5.1 or later, with adb on the PATH:
#   powershell -ExecutionPolicy Bypass -File clean.ps1 -OutFile <path>\cap.txt
#
# Why NFC: the image has no running NFC HAL (android.hardware.nfc.INfc/default), so the persistent
# NFC app times out waiting for it, exits "to recover" and is restarted every few seconds, in
# every capture. `pm disable` does not stop it (a persistent app is restarted anyway) and is reset
# at boot. `pm uninstall --user 0` (the system copy stays) does stop it; `pm hide` is only a
# fallback, untested. The script runs after boot, checks that the loop stopped, captures and puts
# the app back at the end. No capture is made while the loop goes on.
#
# Commands for the device are passed to `adb shell` as one string without inner double quotes:
# Windows PowerShell 5.1 drops those, and the device shell then misreads the command.
# Review the capture against tests/fixtures/README.md before committing it.

param(
    [string]$OutFile = '.\cap.txt',
    [int]$SettleSeconds = 5,   # wait after each step, so a restart already under way is not counted
    [int]$CheckSeconds = 20,   # how long to watch for NFC restarts after each step
    [int]$IdleSeconds = 60,    # quiet time at the end of the capture
    [switch]$KeepNfcOff        # leave NFC off (a reboot does not undo 'uninstall')
)

$Nfc = 'com.google.android.nfc'

function Get-NfcRestarts {
    # Restarts seen in a fresh log over $CheckSeconds.
    adb logcat -c
    Start-Sleep $CheckSeconds
    return @(adb shell logcat -d | Select-String 'Exit current process to recover').Count
}

# 1. Root
adb root | Out-Null
adb wait-for-device
Start-Sleep 2
$id = adb shell id
if ($id -notmatch 'uid=0\(root\)') { Write-Error "adb is not root: $id"; exit 1 }

# 2. Stop the NFC loop: the first step after which no restart is seen wins.
#    Undo commands are collected so the finally block can put NFC back.
$steps = @(
    @{ Name = 'uninstall for user 0'
       Off  = "pm uninstall --user 0 $Nfc"
       On   = "pm install-existing --user 0 $Nfc" },
    @{ Name = 'hide'
       Off  = "pm hide $Nfc"
       On   = "pm unhide $Nfc" }
)
$undo = @("pm enable $Nfc")   # an earlier manual 'pm disable' lasts until the next boot
$method = $null

try {
    $restarts = Get-NfcRestarts
    "NFC restarts in $CheckSeconds s at the start: $restarts"
    if ($restarts -eq 0) {
        $method = 'none needed'
    } else {
        foreach ($s in $steps) {
            "trying: $($s.Name)"
            adb shell $s.Off
            $undo = @($s.On) + $undo
            Start-Sleep $SettleSeconds
            $restarts = Get-NfcRestarts
            "  NFC restarts in $CheckSeconds s: $restarts"
            if ($restarts -eq 0) { $method = $s.Name; break }
        }
    }
    if (-not $method) { throw 'NFC still restarts after every step; no capture made.' }
    "NFC loop stopped ($method)"
    adb shell ps -A -o PID,NAME | Select-String nfc

    # 3. Normal use: Settings, a scroll, home, the clock app, home, then quiet time
    adb logcat -c
    adb shell am start -a android.settings.SETTINGS | Out-Null
    Start-Sleep 5
    adb shell input swipe 540 1800 540 600 300
    Start-Sleep 5
    adb shell input keyevent KEYCODE_HOME
    Start-Sleep 5
    adb shell am start -a android.intent.action.SHOW_ALARMS | Out-Null   # whichever clock app
    Start-Sleep 5
    adb shell input keyevent KEYCODE_HOME
    "quiet for $IdleSeconds s"
    Start-Sleep $IdleSeconds

    # 4. Capture. Saved on the device and pulled, so the file stays UTF-8.
    adb shell 'logcat -d -v threadtime > /data/local/tmp/cap.txt'
    adb pull /data/local/tmp/cap.txt $OutFile
    "saved to $OutFile"
    $nfcLines = @(Select-String -Path $OutFile -Pattern 'nfc' -SimpleMatch).Count
    $problems = @(Select-String -Path $OutFile -Pattern ' [EF] ').Count
    "lines mentioning nfc: $nfcLines; E/F lines: $problems"
}
finally {
    if ($KeepNfcOff) {
        "NFC left off; to restore: adb shell $($undo -join '; adb shell ')"
    } else {
        foreach ($u in $undo) { adb shell $u | Out-Null }
        'NFC restored'
    }
}
