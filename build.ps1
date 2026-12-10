# Doubao Prompt Enhancer - PyInstaller 单文件一键打包脚本
# 用法：在当前目录的 PowerShell 中执行 .\build.ps1

$ErrorActionPreference = "Stop"

Write-Host "[1/3] 检查并安装 PyInstaller..." -ForegroundColor Cyan
python -m pip install --upgrade pyinstaller

Write-Host "[2/3] 开始打包为单文件独立可执行程序 (.exe)..." -ForegroundColor Cyan
python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --noconsole `
    --name "DoubaoPromptEnhancer" `
    --hidden-import "pystray._win32" `
    --hidden-import "PIL._tkinter_finder" `
    --hidden-import "keyboard._winkeyboard" `
    main.py

Write-Host "[3/3] 打包完成！输出文件位于：dist\DoubaoPromptEnhancer.exe" -ForegroundColor Green
