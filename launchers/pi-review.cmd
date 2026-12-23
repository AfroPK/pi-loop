@echo off
REM REVIEWER: a FRESH Qwen4 session (clean 96K context, thinking high) checks .pi-loop\PLAN.md against the task and
REM appends a "### REVIEW CORRECTIONS" block + one extra step above ## Verify. It never deletes or rewrites existing steps.
REM Usage: pi-review [TASK-file] [pi args]   (add -p to run non-interactively)
setlocal
REM Move legacy root PLAN.* state under .pi-loop\ (same rule as linux/_common.sh)
if not exist ".pi-loop" mkdir ".pi-loop"
if exist ".pi-loop\PLAN.md" goto state_ready
if exist ".pi-loop\PLAN.next.md" goto state_ready
if exist ".pi-loop\PLAN.loop" goto state_ready
if exist "PLAN.md" move /Y "PLAN.md" ".pi-loop\PLAN.md" >nul
if exist "PLAN.next.md" move /Y "PLAN.next.md" ".pi-loop\PLAN.next.md" >nul
if exist "PLAN.notes.md" move /Y "PLAN.notes.md" ".pi-loop\PLAN.notes.md" >nul
if exist "PLAN.task.md" move /Y "PLAN.task.md" ".pi-loop\PLAN.task.md" >nul
if exist "PLAN.slice.md" move /Y "PLAN.slice.md" ".pi-loop\PLAN.slice.md" >nul
if exist "PLAN.review.md" move /Y "PLAN.review.md" ".pi-loop\PLAN.review.md" >nul
if exist "PLAN.files" move /Y "PLAN.files" ".pi-loop\PLAN.files" >nul
if exist "PLAN.review.files" move /Y "PLAN.review.files" ".pi-loop\PLAN.review.files" >nul
if exist "PLAN.base" move /Y "PLAN.base" ".pi-loop\PLAN.base" >nul
if exist "PLAN.rehearsal" move /Y "PLAN.rehearsal" ".pi-loop\PLAN.rehearsal" >nul
if exist "PLAN.loop" move /Y "PLAN.loop" ".pi-loop\PLAN.loop" >nul
for %%F in (PLAN.done-*.md PLAN.review.done-*.md) do if exist "%%~F" move /Y "%%~F" ".pi-loop\" >nul
:state_ready
if exist ".git\info" (
    findstr /x /c:".pi-loop/" ".git\info\exclude" >nul 2>&1
    if errorlevel 1 echo .pi-loop/>> ".git\info\exclude"
)
set "MODEL_ID=qwen4-35b-iq3xxs-local"
set "PI_MODEL=qwen4/qwen4-35b-iq3xxs-local"
if not exist ".pi-loop\PLAN.md" (
    echo No .pi-loop\PLAN.md in %CD% - run pi-plan first.
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0ensure-server.ps1" -Alias %MODEL_ID%
if errorlevel 1 exit /b 1
set "TASKARG=Review .pi-loop/PLAN.md now."
if "%~1"=="" goto run
if not exist "%~1" goto run
set "TASKARG=Review .pi-loop/PLAN.md now. The task it was planned from is in %~1 - read it first."
shift
:run
"C:\Program Files\nodejs\node.exe" "%APPDATA%\npm\node_modules\@earendil-works\pi-coding-agent\dist\cli.js" --model %PI_MODEL% --thinking high --no-skills --tools "read,grep,find,ls,edit,bash" --append-system-prompt "%~dp0local-session.md" --append-system-prompt "%~dp0environment.md" --append-system-prompt "%~dp0reviewer.md" --name "review" %1 %2 %3 %4 "%TASKARG%"
