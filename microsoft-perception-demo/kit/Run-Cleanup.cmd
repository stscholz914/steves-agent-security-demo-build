@echo off
REM Removes the scheduled task, Run key, Defender exclusion and staging files the simulation created.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "C:\PerceptionDemo\Invoke-PerceptionAttackSim.ps1" -Stage Cleanup
echo.
echo Cleanup finished.
pause
