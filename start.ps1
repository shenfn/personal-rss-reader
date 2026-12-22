$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3 -X utf8 server.py @args
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    & python -X utf8 server.py @args
} else {
    throw "请先安装 Python 3.10 或以上版本。"
}
exit $LASTEXITCODE
