#requires -Version 5.1
<#
.SYNOPSIS
    构建 TimeSeek 单文件可执行程序（dist\TimeSeek.exe）。
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\build.ps1
#>
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

Write-Host "[1/3] 安装构建依赖..." -ForegroundColor Cyan
python -m pip install -r requirements-dev.txt

Write-Host "[2/3] 生成图标资源（assets/icon.ico）..." -ForegroundColor Cyan
python scripts\make_icon.py

Write-Host "[3/3] PyInstaller 打包..." -ForegroundColor Cyan
python -m PyInstaller --noconfirm --clean TimeSeek.spec

if (Test-Path "dist\TimeSeek.exe") {
    $size = [math]::Round((Get-Item "dist\TimeSeek.exe").Length / 1MB, 1)
    Write-Host "构建完成: dist\TimeSeek.exe ($size MB)" -ForegroundColor Green
} else {
    throw "构建失败：未找到 dist\TimeSeek.exe"
}
