@echo off
REM Run this as the END USER (right-click, Run as administrator). Do not run it as your admin account:
REM the simulation can trigger Defender automatic attack disruption, which isolates the device and contains the account.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "C:\PerceptionDemo\Invoke-PerceptionAttackSim.ps1" -Stage All
echo.
echo Finished. Alerts appear in the Defender portal in about 5 to 15 minutes.
pause
