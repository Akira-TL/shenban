import argparse
from pathlib import Path

from shenban.preparation import prepare_corpus


class Arguments(argparse.Namespace):
    manifest: Path
    archive: Path
    output: Path


def main() -> None:
    parser = argparse.ArgumentParser(description="生成固定版本的单声道语音及训练候选清单")
    parser.add_argument("--manifest", type=Path, default=Path("data/processed/mdsc-audit-v1/manifest.jsonl"))
    parser.add_argument("--archive", type=Path, default=Path("data/raw/mdsc/MDSC 中文构音障碍数据库.zip"))
    parser.add_argument("--output", type=Path, default=Path("data/processed/mdsc-prepared-v1"))
    args = parser.parse_args(namespace=Arguments())
    result = prepare_corpus(args.manifest.resolve(), args.archive.resolve(), args.output.resolve())
    print(result.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
