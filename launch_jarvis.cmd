@echo off
REM filepath: launch_jarvis.cmd
REM JARVIS launcher with logging, diagnostics, virtual-environment support,
REM optional single-instance protection, and command-line argument forwarding.

setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0"
set "ROOT=%~dp0"
set "MAIN=%ROOT%main.py"
set "LOGDIR=%ROOT%logs"
set "LOGFILE=%LOGDIR%\autostart.log"
REM Diagnostics get their own file. Sharing one path here is what produced
REM 'The process cannot access the file because it is being used by another
REM process' on every login, because several handles opened it concurrently.
set "DIAGFILE=%LOGDIR%\diagnostics.log"
set "LOCKDIR=%ROOT%jarvis.lock"
REM Absolute tool paths: PATH at login can be minimal, so a bare `tasklist` or
REM `powershell` may not resolve - which would make the stale-lock check below
REM silently fail and could leave a dead lock blocking every future launch.
set "TASKLIST=%SystemRoot%\System32\tasklist.exe"
set "FIND=%SystemRoot%\System32\find.exe"
set "LOCK_ACQUIRED=0"
set "RESTART_COUNT=0"
set "MAX_RESTARTS=3"
if not defined JARVIS_SINGLE_INSTANCE set "JARVIS_SINGLE_INSTANCE=1"
if not defined JARVIS_AUTO_CHECK set "JARVIS_AUTO_CHECK=1"
if not defined JARVIS_AUTO_RESTART set "JARVIS_AUTO_RESTART=1"
if not exist "%LOGDIR%" mkdir "%LOGDIR%" >nul 2>&1
if not exist "%ROOT%config" mkdir "%ROOT%config" >nul 2>&1

REM Single-instance handling is written with explicit jumps, not an if (...) block.
REM A parenthesised block is parsed as one unit, so %LOCK_LIVE% would be expanded
REM BEFORE call :lock_is_live had a chance to set it - leaving the check reading a
REM stale value and every launch claiming "already running".
REM
REM mkdir is the mutual exclusion: it fails if the directory already exists, and
REM the first thing written inside it is boot.txt, which :lock_is_live treats as
REM "a JARVIS is booting". So the WINNER of the mkdir race is always identifiable
REM by the loser. Writing boot.txt after any intervening command would leave a
REM window in which a loser saw an empty lock and reclaimed a healthy boot - which
REM is what produced the alternating "already running" / "Reclaiming stale lock"
REM storm in autostart.log when several login triggers raced.
if /i not "%JARVIS_SINGLE_INSTANCE%"=="1" goto lock_done
mkdir "%LOCKDIR%" >nul 2>&1
if not errorlevel 1 (
    >"%LOCKDIR%\boot.txt" echo %DATE% %TIME%
    goto lock_acquired
)
REM The lock exists and may be STALE: if JARVIS was killed (Task Manager, a crash,
REM a reboot) its cleanup never ran and this directory survived. Left unchecked a
REM single hard kill would block auto-start forever.
call :lock_is_live
if "%LOCK_LIVE%"=="1" (
    echo JARVIS is already running.>>"%LOGFILE%"
    exit /b 2
)
echo Reclaiming stale JARVIS lock (owner is gone).>>"%LOGFILE%"
rd /s /q "%LOCKDIR%" >nul 2>&1
mkdir "%LOCKDIR%" >nul 2>&1
if errorlevel 1 (
    echo JARVIS is already running.>>"%LOGFILE%"
    exit /b 2
)
REM Reclaimed, so this process owns the lock and must stamp it immediately for the
REM same reason as above: an unstamped reclaimed lock is indistinguishable from a
REM stale one to the next racer.
>"%LOCKDIR%\boot.txt" echo %DATE% %TIME%
:lock_acquired
set "LOCK_ACQUIRED=1"
REM JARVIS stamps its own PID into pid.txt once it is up. Until then the lock's
REM boot.txt marks it as live (see :lock_is_live), so a second launch during
REM startup cannot steal the lock from a JARVIS that is still booting.
:lock_done

REM ---- Is the existing lock owned by a live process? ----
REM Sets LOCK_LIVE=1 when JARVIS is genuinely running, 0 when the lock is stale.
REM Two signals, in order of strength:
REM   1. pid.txt (written by JARVIS once up): alive if tasklist still knows it.
REM   2. no pid.txt yet (still booting): live while boot.txt is recent AND a
REM      python process actually exists to explain that recent boot.
REM
REM The age check alone was a self-perpetuating lockout. Every attempt stamps a
REM fresh boot.txt as it takes the lock, so a crashed attempt left a boot.txt
REM that looked "still booting" for 5 minutes - and the next attempt, seconds
REM later, refused to reclaim it and exited 2. Because each retry re-stamped the
REM file, that refusal renewed itself forever: the log filled with "JARVIS is
REM already running" and JARVIS never started again until someone deleted the
REM lock by hand. A recent boot.txt is only meaningful if something is alive to
REM have written it, so the brand check below gates the age check.
:lock_is_live
set "LOCK_LIVE=0"
set "LOCK_PID="
if exist "%LOCKDIR%\pid.txt" set /p LOCK_PID=<"%LOCKDIR%\pid.txt"
if not defined LOCK_PID goto lock_boot_check
%TASKLIST% /fi "PID eq %LOCK_PID%" /fo csv /nh 2>nul | %FIND% "%LOCK_PID%" >nul
if not errorlevel 1 set "LOCK_LIVE=1"
goto :eof
:lock_boot_check
if not exist "%LOCKDIR%\boot.txt" goto :eof
REM No pid.txt and no python/pythonw process at all means nobody is booting -
REM the lock is a leftover from a crash, a kill, or an earlier refused attempt.
REM Reclaim it immediately rather than waiting out the grace period.
%TASKLIST% /fi "imagename eq pythonw.exe" /fo csv /nh 2>nul | %FIND% "pythonw.exe" >nul
if not errorlevel 1 goto lock_age_check
%TASKLIST% /fi "imagename eq python.exe" /fo csv /nh 2>nul | %FIND% "python.exe" >nul
if not errorlevel 1 goto lock_age_check
goto :eof
:lock_age_check
REM Under 5 minutes old counts as "still booting", so a second launch during
REM startup does not reclaim a healthy lock. The age is computed by PowerShell
REM and dropped in a temp file, then read back here; the inline form makes cmd
REM choke on nested quotes and the parentheses in the PowerShell expression.
set "PSEXE="
if exist "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" set "PSEXE=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not defined PSEXE goto :eof
del "%LOCKDIR%\age.txt" >nul 2>&1
"%PSEXE%" -NoProfile -NonInteractive -Command "$a = ((Get-Date) - (Get-Item -LiteralPath '%LOCKDIR%\boot.txt').LastWriteTime).TotalMinutes; if ($a -lt 5) { 'LIVE' } else { 'STALE' }" >"%LOCKDIR%\age.txt" 2>nul
set "LOCK_AGE="
if exist "%LOCKDIR%\age.txt" set /p LOCK_AGE=<"%LOCKDIR%\age.txt"
del "%LOCKDIR%\age.txt" >nul 2>&1
if /i "%LOCK_AGE%"=="LIVE" set "LOCK_LIVE=1"
goto :eof
REM ---- Locate Python ----
REM Order matters. A virtualenv in the project always wins, then PATH, then the
REM per-user install location. Each candidate is VERIFIED by asking it to report
REM its own version: a bare `where python` can match the Microsoft Store stub
REM (WindowsApps\python.exe), which opens the Store instead of running anything,
REM and would otherwise be selected silently and fail in a confusing way.
set "PYTHON_EXE="
set "PYTHON_REJECTED="

for %%C in (
    "%ROOT%.venv\Scripts\pythonw.exe"
    "%ROOT%venv\Scripts\pythonw.exe"
) do (
    if not defined PYTHON_EXE if exist %%C set "PYTHON_EXE=%%~C"
)

if not defined PYTHON_EXE call :try_candidate "pythonw"
if not defined PYTHON_EXE call :try_candidate "python"

if not defined PYTHON_EXE (
    for %%V in (313 312 311) do (
        if not defined PYTHON_EXE if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\pythonw.exe" (
            set "PYTHON_EXE=%LOCALAPPDATA%\Programs\Python\Python%%V\pythonw.exe"
        )
    )
)

if not defined PYTHON_EXE goto no_python
if not exist "%MAIN%" goto no_main
REM Report what was chosen, including a fallback, so nothing is ever silent.
echo [INFO] Using Python: %PYTHON_EXE%
if defined PYTHON_REJECTED echo [WARN] Skipped unusable interpreter(s): %PYTHON_REJECTED%

set "PYTHONUNBUFFERED=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONPATH=%ROOT%;%PYTHONPATH%"
set "JARVIS_ROOT=%ROOT%"
if not defined JARVIS_ENV set "JARVIS_ENV=production"
if not defined JARVIS_LOG_LEVEL set "JARVIS_LOG_LEVEL=INFO"

REM Far-field mic mode: set JARVIS_MIC_MODE=far to hear a speaker across the
REM room (noise gate nearly off, more distant / quieter voices forwarded).
REM Default "near" keeps the normal tuned gate for desk use.
if not defined JARVIS_MIC_MODE set "JARVIS_MIC_MODE=near"

REM Diagnostics are advisory at launch. They used to be fatal, which meant one
REM missing OPTIONAL package (openpyxl, feedparser, fpdf2) refused to start
REM JARVIS at all - even though the app imports those lazily. The report is
REM written to its own file and the launch continues regardless.
REM Startup speed: diagnostics import every optional package and took several
REM seconds on each boot. They are skipped by default now (set JARVIS_AUTO_CHECK=1
REM to run them manually when something seems broken).
if "%JARVIS_AUTO_CHECK%"=="1" (
    "%PYTHON_EXE%" -m core.diagnostics --fix >>"%DIAGFILE%" 2>&1
    if errorlevel 1 echo [WARN] Diagnostics reported problems. See %DIAGFILE% for details.
)

:launch_jarvis
echo ============================================================>>"%LOGFILE%"
echo JARVIS started: %DATE% %TIME%>>"%LOGFILE%"
echo Project: %ROOT%>>"%LOGFILE%"
echo Python: %PYTHON_EXE%>>"%LOGFILE%"
echo Environment: %JARVIS_ENV%>>"%LOGFILE%"
echo ============================================================>>"%LOGFILE%"
"%PYTHON_EXE%" "%MAIN%" %* >>"%LOGFILE%" 2>&1
set "EXIT_CODE=%ERRORLEVEL%"
if "%EXIT_CODE%"=="0" goto normal_exit
echo JARVIS exited with error code %EXIT_CODE% at %DATE% %TIME%.>>"%LOGFILE%"
if /i not "%JARVIS_AUTO_RESTART%"=="1" goto cleanup
if %RESTART_COUNT% GEQ %MAX_RESTARTS% goto cleanup
set /a RESTART_COUNT+=1
echo Restarting JARVIS, attempt %RESTART_COUNT% of %MAX_RESTARTS%.>>"%LOGFILE%"
timeout /t 3 /nobreak >nul
goto launch_jarvis

:normal_exit
echo JARVIS closed normally at %DATE% %TIME%.>>"%LOGFILE%"
goto cleanup

:no_python
echo [ERROR] Python 3.11+ was not found.
if defined PYTHON_REJECTED echo [ERROR] Found but unusable: %PYTHON_REJECTED%
if defined PYTHON_REJECTED echo [ERROR] That is usually the Microsoft Store stub. Turn it off in:
if defined PYTHON_REJECTED echo [ERROR]   Settings ^> Apps ^> Advanced app settings ^> App execution aliases
if defined PYTHON_REJECTED echo [ERROR]   and switch off python.exe and python3.exe
 echo [ERROR] Install Python from https://www.python.org/downloads/
 echo [ERROR] During install, tick "Add python.exe to PATH".
 echo [ERROR] Then run: powershell -ExecutionPolicy Bypass -File scripts\fix_path.ps1
echo ERROR: No usable Python interpreter found at %DATE% %TIME%.>>"%LOGFILE%"
set "EXIT_CODE=3"
goto cleanup
:no_main
echo [ERROR] main.py was not found next to this launcher:
 echo [ERROR] %MAIN%
echo ERROR: main.py missing at %DATE% %TIME%.>>"%LOGFILE%"
set "EXIT_CODE=3"
goto cleanup

:cleanup
if "%LOCK_ACQUIRED%"=="1" rd /s /q "%LOCKDIR%" >nul 2>&1
endlocal & exit /b %EXIT_CODE%

REM ---- Ask an interpreter to confirm it is real before using it ----
REM Every candidate on PATH is checked two ways: it must not live under
REM WindowsApps (the Microsoft Store alias, which cannot run a script), and it
REM must actually execute and report Python 3.11 or newer. A candidate that
REM fails is remembered so the error message can name it.
:try_candidate
for /f "delims=" %%I in ('where %~1 2^>nul') do (
    if not defined PYTHON_EXE (
        echo %%~I | findstr /i "WindowsApps" >nul
        if errorlevel 1 (
            "%%~I" -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3,11) else 1)" >nul 2>&1
            if errorlevel 1 (
                set "PYTHON_REJECTED=%%~I (too old or not runnable)"
            ) else (
                set "PYTHON_EXE=%%~I"
            )
        ) else (
            set "PYTHON_REJECTED=%%~I (Microsoft Store alias)"
        )
    )
)
goto :eof
