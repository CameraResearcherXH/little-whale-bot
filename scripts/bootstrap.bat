@echo off
REM scripts/bootstrap.bat —— Windows 一键部署
REM
REM 用法（在仓库根目录双击或命令行运行）：
REM   scripts\bootstrap.bat
REM   scripts\bootstrap.bat --with-ollama
REM   scripts\bootstrap.bat --with-rag
REM
REM 需要先装 Python 3.10+（安装时勾选 Add python.exe to PATH）。
setlocal enabledelayedexpansion
chcp 65001 >nul
cd /d "%~dp0.."

set WITH_OLLAMA=0
set WITH_RAG=0
:parse
if "%~1"=="" goto parsed
if /i "%~1"=="--with-ollama" set WITH_OLLAMA=1
if /i "%~1"=="--with-rag" set WITH_RAG=1
if /i "%~1"=="-h" goto help
if /i "%~1"=="--help" goto help
shift
goto parse

:help
echo 用法: scripts\bootstrap.bat [--with-ollama] [--with-rag]
exit /b 0

:parsed
where python >nul 2>nul
if errorlevel 1 (
  echo [X] 找不到 python。请安装 Python 3.10+ 并勾选 Add python.exe to PATH。
  exit /b 1
)
python -V

if not exist ".venv" (
  echo ==^> 创建虚拟环境 .venv
  python -m venv .venv
  if errorlevel 1 exit /b 1
)
call .venv\Scripts\activate.bat
set PY=python

echo ==^> 安装依赖
%PY% -m pip install -U pip wheel
if errorlevel 1 exit /b 1
%PY% -m pip install -r requirements.txt
if errorlevel 1 exit /b 1

echo ==^> 准备 .env
if not exist ".env" (
  copy /y ".env.example" ".env" >nul
  echo    已生成 .env，请填 ALLOWED_GROUPS / ALLOWED_PRIVATE / OWNER_QQ / 模型 KEY
) else (
  echo    .env 已存在，不覆盖
)

echo ==^> 准备数据目录
for %%D in (temp_files temp_draw temp_audio temp_tts stickers profiles journals local_rag) do (
  if not exist "data\%%D" mkdir "data\%%D"
)

if "%WITH_OLLAMA%"=="1" (
  where ollama >nul 2>nul
  if errorlevel 1 (
    echo [!] 没装 Ollama，跳过。下载: https://ollama.com/download
  ) else (
    echo ==^> 拉取本地模型 qwen2.5:7b + bge-m3
    ollama pull qwen2.5:7b
    ollama pull bge-m3
  )
)

if "%WITH_RAG%"=="1" (
  echo ==^> 建本地向量索引
  %PY% scripts\local_rag_index.py
)

echo ==^> 部署体检
%PY% scripts\deploy_check.py

echo.
echo 下一步:
echo   1. 编辑 .env：ALLOWED_GROUPS / ALLOWED_PRIVATE / OWNER_QQ / 模型 KEY
echo   2. 再跑: .venv\Scripts\python.exe scripts\deploy_check.py
echo   3. 启动: .venv\Scripts\python.exe bot.py
echo   4. 本地 RAG（可选）: ollama pull bge-m3 ^&^& python scripts\local_rag_index.py
echo.
echo 详细说明: docs\deploy-local.md
endlocal
