@echo off
title Blurams A22C Controller

:: 1. Start MediaMTX minimized if not already running
tasklist /FI "IMAGENAME eq mediamtx.exe" 2>NUL | find /I /N "mediamtx.exe" >NUL
if not "%ERRORLEVEL%"=="0" (
    echo [1/3] Starting MediaMTX...
    start "MediaMTX" /MIN /D "C:\mediamtx" "C:\mediamtx\mediamtx.exe"
    timeout /t 2 /nobreak >NUL
)

:: 2. Start the headless Blurams bridge in its own minimized window
echo [2/3] Starting Blurams A22C Headless Bridge...
start "BluramsBridge" /MIN /D "C:\github\projects\blurams_tiny_client" cmd /c "python blurams_rtsp_bridge.py --headless --camera "A22C""

:: 3. Poll with ffprobe until MediaMTX reports a live stream on a22c
echo [3/3] Waiting for rtsp://127.0.0.1:8554/a22c to go live...
set /a ATTEMPTS=0
set /a MAX_ATTEMPTS=30

:WAIT_LOOP
set /a ATTEMPTS+=1
ffprobe -v error -rtsp_transport tcp -show_entries stream=codec_type -of default=noprint_wrappers=1 "rtsp://127.0.0.1:8554/a22c" >NUL 2>&1
if "%ERRORLEVEL%"=="0" goto OPEN_PLAYER

if %ATTEMPTS% GEQ %MAX_ATTEMPTS% (
    echo.
    echo [ERROR] Stream did not come online within 60 seconds.
    echo         Restore the minimized BluramsBridge window to check if login expired.
    pause
    goto CLEANUP
)

echo       Waiting for A22C stream... (%ATTEMPTS%/%MAX_ATTEMPTS%)
timeout /t 2 /nobreak >NUL
goto WAIT_LOOP

:OPEN_PLAYER
echo [LIVE] Stream is ready! Opening Live View...
echo        (Close the video window or press Q to shut everything down cleanly)
ffplay -loglevel warning -rtsp_transport tcp -fflags nobuffer -flags low_delay -window_title "Blurams A22C Live" -x 640 -y 360 rtsp://127.0.0.1:8554/a22c

:CLEANUP
echo.
echo [CLEANUP] Closing Blurams Bridge, FFmpeg, and MediaMTX...
taskkill /FI "WINDOWTITLE eq BluramsBridge*" /T /F >NUL 2>&1
taskkill /IM mediamtx.exe /F >NUL 2>&1
echo [DONE] Everything stopped cleanly.
timeout /t 2 /nobreak >NUL