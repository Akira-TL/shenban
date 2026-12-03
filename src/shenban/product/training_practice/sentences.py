from unicodedata import normalize
from uuid import UUID

from shenban.product.contents.models import BookPage, PracticeItem, ScenarioStep
from shenban.product.errors import ProductError


def attempt_answer(
    item: PracticeItem | ScenarioStep | BookPage, answer: str | None, blocks: tuple[UUID, ...] | None
) -> str | None:
    if not isinstance(item, PracticeItem) or item.kind != "sentence":
        if blocks is not None:
            raise ProductError(422, "VALIDATION_FAILED", "只有拼句练习可以提交词块")
        return answer
    if blocks is None:
        if answer is not None:
            raise ProductError(422, "VALIDATION_FAILED", "请按当前题目的词块顺序提交拼句")
        return None
    available = {block.block_id: block.text for block in item.word_blocks}
    if len(set(blocks)) != len(blocks) or any(block not in available for block in blocks):
        raise ProductError(422, "VALIDATION_FAILED", "词块必须属于本题且每个实例只能使用一次")
    assembled = normalize("NFC", "".join(available[block] for block in blocks).strip())
    if not 1 <= len(assembled) <= 2000:
        raise ProductError(422, "VALIDATION_FAILED", "拼好的句子须为 1 至 2000 字符")
    return assembled
