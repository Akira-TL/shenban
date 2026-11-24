import argparse
from pathlib import Path

from shenban.corpus import audit_corpus


class Arguments(argparse.Namespace):
    archive: Path
    output: Path


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description="只读审计 MDSC 原始包并生成派生数据清单")
    parser.add_argument("--archive", type=Path, default=root / "data/raw/mdsc/MDSC 中文构音障碍数据库.zip")
    parser.add_argument("--output", type=Path, default=root / "data/processed/mdsc-audit-v1")
    args = parser.parse_args(namespace=Arguments())
    summary = audit_corpus(args.archive.resolve(), args.output.resolve())
    print(
        f"完成：{summary.samples} 条，结构可用 {summary.eligible} 条，总时长 {summary.duration_seconds / 3600:.4f} 小时"
    )
    print(f"问题记录 {len(summary.findings)} 项；清单：{args.output / 'manifest.jsonl'}")


if __name__ == "__main__":
    main()
