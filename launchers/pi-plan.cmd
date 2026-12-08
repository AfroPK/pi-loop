@echo off
REM PLANNER: Qwen4 35B-A3B (llama-swap id qwen4-35b-iq3xxs-local, 128K ctx) at thinking high. Writes PLAN.md, PLAN.notes.md,
REM PLAN.files/ (code written once) and PLAN.next.md (later slices). It may run bash for checks and a rehearsal in
REM PLAN.rehearsal/, but planner.md forbids changing project files.
REM Usage: pi-plan "task" [pi args]   |   pi-plan TASK.md   |   pi-plan   (no task: plan the next slice of PLAN.next.md)
REM Add -p to plan non-interactively. High is the default: medium caps Qwen4 at ~4K thinking tokens per step; avoid xhigh.
setlocal
set "MODEL_ID=qwen4-35b-iq3xxs-local"
set "PI_MODEL=qwen4/qwen4-35b-iq3xxs-local"
REM No task = no argument that is not a flag (or the value of --thinking/--model/--name). pi-pe passes -p "task".
set "NEXTMODE=1"
call :scan %*
if not defined NEXTMODE goto server
if not exist "PLAN.next.md" (
    echo No task given and no PLAN.next.md here. Usage: pi-plan "task"   or   pi-plan TASK.md
    exit /b 1
)
if not exist "PLAN.md" goto server
REM Never overwrite a plan that still has open boxes
findstr /r /c:"^- \[ \]" "PLAN.md" >nul
if not errorlevel 1 (
    echo PLAN.md still has unticked items - run pi-exec to finish it first, or move it away.
    exit /b 1
)
set /a N=1
:nextname
if exist "PLAN.done-%N%.md" (set /a N+=1 & goto nextname)
move /Y "PLAN.md" "PLAN.done-%N%.md" >nul
echo Archived the finished PLAN.md as PLAN.done-%N%.md
:server
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0ensure-server.ps1" -Alias %MODEL_ID%
if errorlevel 1 exit /b 1
REM Full node path: a stray quote in PATH can hide node from cmd's PATH search
set PI="C:\Program Files\nodejs\node.exe" "%APPDATA%\npm\node_modules\@earendil-works\pi-coding-agent\dist\cli.js" --model %PI_MODEL% --thinking high --no-skills --tools "read,grep,find,ls,write,edit,bash" --append-system-prompt "%~dp0local-session.md" --append-system-prompt "%~dp0environment.md" --append-system-prompt "%~dp0planner.md" --name "plan"
REM goto instead of an if-block: a task text with ( ) in %* would break a block
if not defined NEXTMODE goto plain
%PI% %* "Plan the next slice: the FIRST '## Slice' section of PLAN.next.md is your whole task. Read it, then follow the planner rules. When PLAN.md is written, remove that section from PLAN.next.md with the edit tool (keep the other slices); if no slices are left, delete PLAN.next.md."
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
