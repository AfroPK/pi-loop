@echo off
REM PLANNER: Qwen4 35B-A3B (llama-swap id qwen4-35b-iq3xxs-local, 96K ctx) at thinking high. Writes .pi-loop\PLAN.md,
REM .pi-loop\PLAN.notes.md, .pi-loop\PLAN.files/ (code written once) and .pi-loop\PLAN.next.md (later slices). It may run
REM bash for checks and a rehearsal in .pi-loop\PLAN.rehearsal/, but planner.md forbids changing project files.
REM Usage: pi-plan "task" [pi args]   |   pi-plan TASK.md   |   pi-plan   (no task: plan the next slice of .pi-loop\PLAN.next.md)
REM Add -p to plan non-interactively. High is the default: medium caps Qwen4 at ~4K thinking tokens per step; avoid xhigh.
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
REM No task = no argument that is not a flag (or the value of --thinking/--model/--name). pi-pe passes -p "task".
set "NEXTMODE=1"
call :scan %*
if not defined NEXTMODE goto server
if not exist ".pi-loop\PLAN.next.md" (
    echo No task given and no .pi-loop\PLAN.next.md here. Usage: pi-plan "task"   or   pi-plan TASK.md
    exit /b 1
)
if not exist ".pi-loop\PLAN.md" goto server
REM Never overwrite a plan that still has open boxes
findstr /r /c:"^- \[ \]" ".pi-loop\PLAN.md" >nul
if not errorlevel 1 (
    echo .pi-loop\PLAN.md still has unticked items - run pi-exec to finish it first, or move it away.
    exit /b 1
)
set /a N=1
:nextname
if exist ".pi-loop\PLAN.done-%N%.md" (set /a N+=1 & goto nextname)
move /Y ".pi-loop\PLAN.md" ".pi-loop\PLAN.done-%N%.md" >nul
echo Archived the finished .pi-loop\PLAN.md as .pi-loop\PLAN.done-%N%.md
:server
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0ensure-server.ps1" -Alias %MODEL_ID%
if errorlevel 1 exit /b 1
REM Full node path: a stray quote in PATH can hide node from cmd's PATH search
set PI="C:\Program Files\nodejs\node.exe" "%APPDATA%\npm\node_modules\@earendil-works\pi-coding-agent\dist\cli.js" --model %PI_MODEL% --thinking high --no-skills --tools "read,grep,find,ls,write,edit,bash" --append-system-prompt "%~dp0local-session.md" --append-system-prompt "%~dp0environment.md" --append-system-prompt "%~dp0planner.md" --name "plan"
REM goto instead of an if-block: a task text with ( ) in %* would break a block
if not defined NEXTMODE goto plain
%PI% %* "Plan the next slice: the FIRST '## Slice' section of .pi-loop/PLAN.next.md is your whole task. Read it, then follow the planner rules. When .pi-loop/PLAN.md is written, remove that section from .pi-loop/PLAN.next.md with the edit tool (keep the other slices); if no slices are left, delete .pi-loop/PLAN.next.md."
goto :eof
:plain
%PI% %*
goto :eof

:scan
set "C=%~1"
if not defined C goto :eof
set "C=%C:~0,1%"
if /I "%~1"=="--thinking" goto scanvalue
if /I "%~1"=="--model" goto scanvalue
if /I "%~1"=="--name" goto scanvalue
if "%C%"=="-" goto scannext
set "NEXTMODE="
goto :eof
:scanvalue
shift
:scannext
shift
goto scan
