# High-CPU capture on the Android emulator (Google APIs image, userdebug, so `adb root` works).
# Starts two busy `yes` processes per core for a while and drives the UI from adb during the
# load, then saves logcat. Made the case evals/cases/simulator_medium_phone_api_37_5_high_cpu.txt.
#
# Run from Windows PowerShell 5.1 or later, with adb on the PATH:
#   powershell -ExecutionPolicy Bypass -File high_cpu.ps1 -OutFile <path>\cap.txt
#
# The UI actions must fall inside the load: the emulator janks on app launches even without load,
# so slow-UI lines outside it prove nothing. The busy processes never appear in the log, only
# their effects. Commands for the device are passed without inner double quotes (Windows
# PowerShell 5.1 drops those). Swipe coordinates fit a 1080x2400 screen (`adb shell wm size`).
# Review the capture against tests/fixtures/README.md before committing it.

param(
    [string]$OutFile = '.\cap.txt',
    [int]$Seconds = 40,        # length of the load
    [int]$PerCore = 2          # busy processes per core
)

function Invoke-Swipes([int]$Count) {
    foreach ($i in 1..$Count) {
        adb shell input swipe 540 1800 540 600 150
        Start-Sleep -Milliseconds 400
    }
}

adb root | Out-Null
adb wait-for-device
Start-Sleep 2
adb shell am start -a android.settings.SETTINGS | Out-Null   # an app on screen: not frozen
Start-Sleep 2
adb logcat -c

# The load runs in a background job, so the UI script below starts 3 s after it.
$load = "n=`$(( `$(nproc) * $PerCore )); for i in `$(seq `$n); do timeout $Seconds yes > /dev/null & done; wait"
$job = Start-Job -ScriptBlock { param($cmd) adb shell $cmd } -ArgumentList $load
Start-Sleep 3
adb shell top -b -n 1 -m 5

Invoke-Swipes 10
adb shell am start -a android.settings.WIFI_SETTINGS | Out-Null
Invoke-Swipes 5
adb shell input keyevent KEYCODE_HOME
adb shell am start -a android.intent.action.DIAL | Out-Null
adb shell input keyevent KEYCODE_HOME

$job | Wait-Job | Remove-Job
$count = @(adb shell logcat -d | Select-String 'Skipped \d+ frames|Slow dispatch|Slow delivery|Davey').Count
"slow-UI lines in the log: $count (near 0: raise -PerCore)"

# Saved on the device and pulled, so the file stays UTF-8.
adb shell 'logcat -d -v threadtime > /data/local/tmp/cap.txt'
adb pull /data/local/tmp/cap.txt $OutFile
"saved to $OutFile"
