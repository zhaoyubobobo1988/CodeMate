"""One macOS bundle with separate GUI, loopback API and stdio Codex processes."""
import os
import sys


def main():
    os.umask(0o077)
    if sys.argv[1:2] == ["--server"]:
        import uvicorn
        from codemate.app import app

        uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[2]), loop="asyncio",
                    http="h11", ws="none", log_config=None, access_log=False)
    elif sys.argv[1:] == ["--codex-bridge"]:
        from codemate.codex import main as bridge

        # Finder omits Homebrew's node binary, needed by npm-installed Codex.
        os.environ["PATH"] = os.environ.get("PATH", os.defpath) + ":/opt/homebrew/bin:/usr/local/bin"
        bridge()
    else:
        from codemate_client.__main__ import main as desktop

        sys.argv.extend(["--local-server", "--app"])
        return desktop()


if __name__ == "__main__":
    raise SystemExit(main())
