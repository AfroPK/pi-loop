@echo off
REM EXECUTOR: Qwen4 35B-A3B, the planner's model (llama-swap id qwen4-35b-iq3xxs-local, 128K ctx) at thinking medium, full tools.
REM Follows PLAN.md step by step, ticks boxes only with proof, writes to ## Blockers when stuck.
REM Usage: pi-exec [pi args]   (in the folder where pi-plan wrote PLAN.md; add -p to run non-interactively)
REM Same model as the planner, so no llama-swap model swap. Inkling 2 Mini on RedStrata is the alternative (docs\MODELS.md).
setlocal
set "MODEL_ID=qwen4-35b-iq3xxs-local"
set "PI_MODEL=qwen4/qwen4-35b-iq3xxs-local"
if not exist "PLAN.md" (
    echo No PLAN.md in %CD% - run pi-plan "task" here first.
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0ensure-server.ps1" -Alias %MODEL_ID%
if errorlevel 1 exit /b 1
"C:\Program Files\nodejs\node.exe" "%APPDATA%\npm\node_modules\@earendil-works\pi-coding-agent\dist\cli.js" --model %PI_MODEL% --thinking medium --no-skills --append-system-prompt "%~dp0local-session.md" --append-system-prompt "%~dp0environment.md" --append-system-prompt "%~dp0executor.md" --name "exec" @PLAN.md "Execute PLAN.md now, step by step." %*
