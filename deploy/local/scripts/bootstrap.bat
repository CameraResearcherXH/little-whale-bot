@echo off
REM 本地全栈引导（Windows）：只做准备，不自动装 Ollama / 不覆盖已有 .env
setlocal
cd /d "%~dp0\..\..\.."

python --version
if errorlevel 1 (
  echo 找不到 python；先装 Python 3.10+
  pause
  exit /b 1
)

if not exist .env (
  copy deploy\local\.env.example .env >nul
  echo 已创建 .env
) else (
  echo 已有 .env，不覆盖
)

echo.
echo == 硬件 / 模型推荐 ==
python scripts\recommend_model.py

echo.
echo 下一步：
echo   1. 安装 Ollama: https://ollama.com/download
echo   2. 拉推荐模型: ollama pull ^<上面推荐^>
echo   3. 填 .env: ALLOWED_GROUPS / ALLOWED_PRIVATE / OWNER_QQ / ROLEPLAY_*
echo   4. 启动: python bot.py
echo   5. 体检: python scripts\deploy_check.py
pause
