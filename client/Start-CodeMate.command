#!/bin/zsh
set -eu
cd "${0:A:h}"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if ! command -v uv >/dev/null; then
    echo "需要先安装 uv。也可以直接打开已打包的 CodeMate.app。"
    exit 1
fi
uv sync --locked --python 3.12 --link-mode copy
uv sync --project ../server --locked --python 3.12 --link-mode copy
umask 077
exec .venv/bin/python -m codemate_client --local-server --app
