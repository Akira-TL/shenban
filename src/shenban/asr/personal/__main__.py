import argparse
import os
from pathlib import Path
from threading import Thread

from shenban.asr.personal.files import open_run, read_request


class Arguments(argparse.Namespace):
    directory: Path
    guard_parent: bool


def watch_parent() -> None:
    try:
        while os.read(0, 4096):
            pass
    finally:
        os._exit(1)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--guard-parent", action="store_true")
    args = parser.parse_args(namespace=Arguments())
    if args.guard_parent:
        Thread(target=watch_parent, daemon=True).start()
    os.umask(0o077)
    with open_run(args.directory) as directory:
        request, recordings = read_request(directory)
        from shenban.asr.personal.execution import execute

        execute(directory, request, recordings)


if __name__ == "__main__":
    main()
