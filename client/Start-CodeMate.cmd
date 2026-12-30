@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Lib\site-packages\win32\win32crypt.pyd" (
    uv sync --locked --link-mode copy
    if errorlevel 1 (
        pause
        exit /b 1
    )
)
for %%P in (pygments ziamath) do if not exist ".venv\Lib\site-packages\%%P\__init__.py" (
    uv sync --locked --link-mode copy
    if errorlevel 1 exit /b 1
)
if not exist "..\server\.venv\Lib\site-packages\win32\win32crypt.pyd" (
    uv sync --project "..\server" --locked --link-mode copy
    if errorlevel 1 (
        pause
        exit /b 1
    )
)
start "" ".venv\Scripts\pythonw.exe" -m codemate_client --local-server
