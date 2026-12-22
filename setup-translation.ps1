$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
if (-not (Test-Path -LiteralPath ".venv-translation\Scripts\python.exe")) {
    & py -3 -m venv .venv-translation
    if ($LASTEXITCODE -ne 0) { throw "创建虚拟环境失败" }
}
& .\.venv-translation\Scripts\python.exe -m pip install -r translation-requirements.txt
if ($LASTEXITCODE -ne 0) { throw "安装翻译依赖失败" }
& .\.venv-translation\Scripts\python.exe -X utf8 setup_model.py
if ($LASTEXITCODE -ne 0) { throw "下载翻译模型失败" }
