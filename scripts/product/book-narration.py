import argparse
import re
import subprocess
import sys
import tempfile
import wave
from array import array
from dataclasses import dataclass
from pathlib import Path

SOURCE = Path("docs/content/drafts/绘本故事草稿.md")
BOOKS = {"小熊的新朋友": "bear", "勇敢的小火车": "train", "彩虹是什么": "rainbow"}
HEADING = re.compile(r"^(#{2,3}) (.+)$", re.MULTILINE)
PAGE = re.compile(r"第([1-9][0-9]*)页：(.+)")
BODY = re.compile(r"^\*\*正文\*\*\s*\n(.+?)(?=^\*\*画面说明\*\*)", re.MULTILINE | re.DOTALL)


@dataclass(frozen=True)
class StoryPage:
    book: str
    index: int
    title: str
    body: str


def read_pages(source: Path) -> tuple[StoryPage, ...]:
    manuscript = source.read_text(encoding="utf-8")
    headings = list(HEADING.finditer(manuscript))
    pages: list[StoryPage] = []
    book = ""
    for heading, following in zip(headings, headings[1:], strict=False):
        level, title = heading.groups()
        if level == "##":
            book = BOOKS.get(title, "")
            continue
        page = PAGE.fullmatch(title)
        if not book or page is None:
            continue
        match = BODY.search(manuscript, heading.end(), following.start())
        if match is None or not match[1].strip():
            raise ValueError(f"正文欠缺：{book} {title}")
        pages.append(StoryPage(book, int(page[1]), page[2], match[1].strip()))
    expected = [(book_id, index) for book_id in BOOKS.values() for index in range(1, 9)]
    if [(page.book, page.index) for page in pages] != expected:
        raise ValueError("三本书应分别提供连续的八页正文")
    return tuple(pages)


def render(page: StoryPage, output: Path, temporary: Path) -> float:
    target = output / page.book / f"{page.index:02d}.wav"
    target.parent.mkdir(exist_ok=True)
    subprocess.run(
        ["espeak-ng", "-v", "cmn", "-s", "145", "-a", "65", "-b", "1", "-w", str(temporary), "--stdin"],
        input=page.body,
        encoding="utf-8",
        check=True,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-n",
            "-i",
            str(temporary),
            "-map_metadata",
            "-1",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(target),
        ],
        check=True,
    )
    with wave.open(str(target), "rb") as audio:
        seconds = audio.getnframes() / audio.getframerate()
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, 16_000) or seconds < 2:
            raise ValueError(f"审阅配音格式或长度有误：{target}")
        samples = array("h", audio.readframes(audio.getnframes()))
    if sys.byteorder == "big":
        samples.byteswap()
    peak = max(map(abs, samples), default=0)
    if not 1000 <= peak < 32_767:
        raise ValueError(f"审阅配音信号过低或削波：{target}")
    return seconds


def main() -> None:
    parser = argparse.ArgumentParser(description="从原稿生成未获准上线的中文配音审阅稿")
    parser.add_argument("--output", type=Path, required=True, help="outputs 下未存在的运行目录")
    output = parser.parse_args().output.resolve()
    outputs = Path("outputs").resolve()
    if not output.is_relative_to(outputs) or output == outputs:
        parser.error("--output 必须位于项目 outputs 下")
    pages = read_pages(SOURCE)
    output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=output) as directory:
        intermediate = Path(directory) / "speech.wav"
        lines = ["书籍\t页码\t页名\t时长秒数"]
        for page in pages:
            seconds = render(page, output, intermediate)
            lines.append(f"{page.book}\t{page.index}\t{page.title}\t{seconds:.2f}")
    (output / "duration.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"生成 {len(pages)} 段审阅配音，明细在 {output / 'duration.tsv'}")


if __name__ == "__main__":
    main()
