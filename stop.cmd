@echo off
rem Stops RepoMind. Indexed repositories and settings are kept.
cd /d "%~dp0"
docker compose --profile full --profile local-ai stop
if errorlevel 1 pause
