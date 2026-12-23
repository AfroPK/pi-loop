@echo off
REM One-shot planner/reviewer/executor: pi-plan writes .pi-loop\PLAN.md non-interactively (medium), pi-review (fresh
REM session, medium) appends review corrections non-interactively, then pi-exec opens interactively (low) to carry it out.
REM Usage: pi-pe "task description"   or   pi-pe TASK.md   (a file is passed as @file to the planner and to the reviewer)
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
if "%~1"=="" (
    echo Usage: pi-pe "task description"  or  pi-pe TASK.md
    exit /b 1
)
REM Keep the previous plan as .pi-loop\PLAN.old.md so a stale .pi-loop\PLAN.md is never executed
if exist ".pi-loop\PLAN.md" move /Y ".pi-loop\PLAN.md" ".pi-loop\PLAN.old.md" >nul
if exist ".pi-loop\PLAN.notes.md" del ".pi-loop\PLAN.notes.md"
if exist ".pi-loop\PLAN.files" rmdir /s /q ".pi-loop\PLAN.files"
if exist ".pi-loop\PLAN.base" rmdir /s /q ".pi-loop\PLAN.base"
if exist ".pi-loop\PLAN.review.md" del ".pi-loop\PLAN.review.md"
if exist ".pi-loop\PLAN.review.files" rmdir /s /q ".pi-loop\PLAN.review.files"
REM Remove a junction/symlinked node_modules safely before deleting the rehearsal copy
if exist ".pi-loop\PLAN.rehearsal\node_modules" rmdir ".pi-loop\PLAN.rehearsal\node_modules" >nul 2>&1
if exist ".pi-loop\PLAN.rehearsal" rmdir /s /q ".pi-loop\PLAN.rehearsal"
REM A new task must not inherit slices left over from an older task
if exist ".pi-loop\PLAN.next.md" move /Y ".pi-loop\PLAN.next.md" ".pi-loop\PLAN.next.old.md" >nul
if not exist "%~1" goto textask
copy /Y "%~1" ".pi-loop\PLAN.task.md" >nul
goto planit
:textask
REM Task text can hold ( ) & | - write it via an env var so cmd never parses it
set "PE_TASK=%~1"
powershell -NoProfile -Command "Set-Content -Encoding utf8 -Path '.pi-loop/PLAN.task.md' -Value $env:PE_TASK"
:planit
call "%~dp0pi-plan.cmd" -p "Plan the task described in .pi-loop/PLAN.task.md (read it first)."
if errorlevel 1 exit /b 1
if not exist ".pi-loop\PLAN.md" (
    echo Planner did not write .pi-loop\PLAN.md - run pi-plan interactively to see why.
    exit /b 1
)
call "%~dp0pi-review.cmd" .pi-loop\PLAN.task.md -p
if errorlevel 1 echo Review failed - executing the unreviewed plan.
call "%~dp0pi-exec.cmd"
