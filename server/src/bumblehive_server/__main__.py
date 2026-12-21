import argparse
import os
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--desktop", type=Path)
    directory = parser.parse_args().desktop
    if directory is not None:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == "posix":
            directory.chmod(0o700)
        from .desktop import serve

        try:
            serve(directory)
        except OSError as exc:
            (directory / "error").write_text(
                "桌面服务启动失败，请检查本地端口占用和目录权限", encoding="utf-8"
            )
            raise SystemExit(1) from exc
        return

    import uvicorn
    from .app import create_app
    from .settings import ServerSettings

    settings = ServerSettings.from_env()
    # A standalone development server must not claim desktop tasks by default.
    app = create_app(scheduling=os.getenv("BUMBLEHIVE_SCHEDULER") == "1")
    uvicorn.run(app, host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
