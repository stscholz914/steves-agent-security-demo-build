@echo off
rem Starts the viewer. Config path can be overridden with RCP_CONFIG.
if "%RCP_CONFIG%"=="" set RCP_CONFIG=%USERPROFILE%\.scout\tmp-rcp\viewer.config.json
python "%~dp0server.py"
