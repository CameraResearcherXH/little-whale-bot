@echo off
REM scripts/local_cover_demucs_rvc.bat —— 本地翻唱参考实现（Windows）
REM
REM 被 services/local_cover.py 调用：
REM   local_cover_demucs_rvc.bat <输入音频> <输出文件>
REM   env: COVER_TITLE / COVER_GENDER / COVER_PITCH / COVER_WITH_INST
REM
REM 依赖：
REM   pip install demucs
REM   ffmpeg（放到 PATH）
REM   RVC：装好后设 RVC_INFER_CMD / RVC_MODEL / RVC_INDEX
REM
REM .env：
REM   LOCAL_COVER_CMD=D:\qq-grok-bot\scripts\local_cover_demucs_rvc.bat
REM
REM 没装 RVC 时会明确失败，不会拿「只分离了人声」冒充翻唱。
setlocal enabledelayedexpansion
chcp 65001 >nul

set IN=%~1
set OUT=%~2
if "%IN%"=="" (echo 缺输入音频 & exit /b 2)
if "%OUT%"=="" (echo 缺输出文件 & exit /b 2)
if "%COVER_WITH_INST%"=="" set COVER_WITH_INST=1
if "%COVER_PITCH%"=="" set COVER_PITCH=%RVC_PITCH%
if "%COVER_PITCH%"=="" set COVER_PITCH=0

where ffmpeg >nul 2>nul || (echo 缺 ffmpeg & exit /b 3)
where demucs >nul 2>nul || (echo 缺 demucs: pip install demucs & exit /b 3)

set TMP=%TEMP%\qqbot_cover_%RANDOM%_%RANDOM%
mkdir "%TMP%"

echo [local-cover] 分离人声/伴奏… 1>&2
demucs -n htdemucs --two-stems=vocals -o "%TMP%" "%IN%" >nul
if errorlevel 1 (echo Demucs 失败 & rmdir /s /q "%TMP%" & exit /b 4)

set VOCAL=
set INST=
for /r "%TMP%" %%F in (vocals.wav) do if not defined VOCAL set VOCAL=%%F
for /r "%TMP%" %%F in (no_vocals.wav) do if not defined INST set INST=%%F
if not defined VOCAL (echo 没产出 vocals.wav & rmdir /s /q "%TMP%" & exit /b 4)

if "%RVC_INFER_CMD%"=="" (
  echo 只做了人声分离，未配置 RVC（RVC_INFER_CMD / RVC_MODEL）。 1>&2
  echo 装好 RVC 后再试；或把 NODE_COVER 改回 1 用算力机。 1>&2
  rmdir /s /q "%TMP%"
  exit /b 5
)
if "%RVC_MODEL%"=="" (
  echo 未配置 RVC_MODEL。 1>&2
  rmdir /s /q "%TMP%"
  exit /b 5
)

echo [local-cover] RVC 变声 pitch=%COVER_PITCH%… 1>&2
python "%RVC_INFER_CMD%" --input "%VOCAL%" --output "%TMP%\vocal_rvc.wav" --model "%RVC_MODEL%" --pitch %COVER_PITCH%
if errorlevel 1 (echo RVC 失败 & rmdir /s /q "%TMP%" & exit /b 5)

if "%COVER_WITH_INST%"=="1" if defined INST (
  echo [local-cover] 混音… 1>&2
  ffmpeg -y -i "%TMP%\vocal_rvc.wav" -i "%INST%" -filter_complex "[0:a]volume=1.0[v];[1:a]volume=0.75[i];[v][i]amix=inputs=2:duration=longest" -b:a 320k "%OUT%" >nul 2>nul
) else (
  copy /y "%TMP%\vocal_rvc.wav" "%OUT%" >nul
)

if not exist "%OUT%" (echo 没有产出成品 & rmdir /s /q "%TMP%" & exit /b 6)
rmdir /s /q "%TMP%"
echo [local-cover] 完成: %OUT% 1>&2
endlocal
