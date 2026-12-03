import re
from dataclasses import dataclass
from pathlib import Path

BOOK_SOURCE = Path("docs/content/drafts/绘本故事草稿.md")
SCENARIO_SOURCE = Path("docs/content/drafts/情景对话草稿.md")

BOOKS = (
    ("bear", "小熊的新朋友", "动物"),
    ("train", "勇敢的小火车", "情绪"),
    ("rainbow", "彩虹是什么", "生活"),
)
SCENARIOS = (
    ("school", "学校", "在学校"),
    ("home", "家庭", "在家里"),
    ("shopping", "购物", "去购物"),
    ("hospital", "医院", "去医院"),
    ("park", "公园", "在公园"),
)


@dataclass(frozen=True)
class BookPageDraft:
    number: int
    title: str
    body: str
    read_along: str
    discussion: str


@dataclass(frozen=True)
class BookDraft:
    key: str
    title: str
    category: str
    pages: tuple[BookPageDraft, ...]
    creation: str


@dataclass(frozen=True)
class SceneStepDraft:
    number: int
    title: str
    prompt: str
    references: tuple[str, ...]
    response_rule: str


@dataclass(frozen=True)
class SceneDraft:
    key: str
    title: str
    steps: tuple[SceneStepDraft, ...]


def section(source: str, level: int, title: str) -> str:
    part = re.compile(rf"^{'#' * level} {re.escape(title)}[ \t]*$", re.MULTILINE)
    matches = tuple(part.finditer(source))
    if len(matches) != 1:
        raise ValueError(f"源文稿的小节缺失或重复：{title}")
    start = matches[0].end()
    next_heading = re.compile(rf"^#{{1,{level}}} ", re.MULTILINE).search(source, start)
    return source[start : next_heading.start() if next_heading else len(source)]


def field(block: str, label: str) -> str:
    text = re.search(rf"^\*\*{re.escape(label)}\*\*：(.+)$", block, re.MULTILINE)
    if text is None or not text[1].strip():
        raise ValueError(f"源文稿缺少字段：{label}")
    return text[1].strip()


def numbered_sections(block: str, unit: str, count: int) -> tuple[tuple[int, str, str], ...]:
    pattern = re.compile(rf"^### 第([1-9][0-9]*){unit}：(.+)$", re.MULTILINE)
    matches = tuple(pattern.finditer(block))
    if tuple(int(match[1]) for match in matches) != tuple(range(1, count + 1)):
        raise ValueError(f"源文稿需完整提供从 1 到 {count} 的{unit}索引")
    return tuple((int(match[1]), match[2].strip(), section(block, 3, match[0][4:])) for match in matches)


def read_books(root: Path) -> tuple[BookDraft, ...]:
    manuscript = (root / BOOK_SOURCE).read_text(encoding="utf-8")
    result = []
    for key, title, category in BOOKS:
        block = section(manuscript, 2, title)
        pages = []
        for number, page_title, page in numbered_sections(block, "页", 8):
            body = re.search(r"^\*\*正文\*\*\s*\n(.+?)(?=^\*\*画面说明\*\*)", page, re.MULTILINE | re.DOTALL)
            if body is None or not body[1].strip():
                raise ValueError(f"绘本页缺正文：{title}第{number}页")
            pages.append(
                BookPageDraft(number, page_title, body[1].strip(), field(page, "可选跟读"), field(page, "交流提示"))
            )
        result.append(BookDraft(key, title, category, tuple(pages), field(block, "全书创编提示")))
    return tuple(result)


def read_scenes(root: Path) -> tuple[SceneDraft, ...]:
    manuscript = (root / SCENARIO_SOURCE).read_text(encoding="utf-8")
    result = []
    for key, heading, title in SCENARIOS:
        block = section(manuscript, 2, heading)
        steps = []
        for number, step_title, step in numbered_sections(block, "步", 5):
            prompt = field(step, "具体情境") + "\n" + field(step, "对孩子的提问")
            examples = tuple(re.findall(r"“([^”]+)”", field(step, "参考表达")))
            if not examples:
                raise ValueError(f"情景步骤缺少可使用的参考表达：{heading}第{number}步")
            response = "\n".join(
                (
                    field(step, "开放回答提示"),
                    "拒绝方式。" + field(step, "拒绝方式"),
                    "求助方式。" + field(step, "求助方式"),
                    "跳过方式。" + field(step, "跳过方式"),
                )
            )
            steps.append(SceneStepDraft(number, step_title, prompt, examples, response))
        result.append(SceneDraft(key, title, tuple(steps)))
    return tuple(result)
