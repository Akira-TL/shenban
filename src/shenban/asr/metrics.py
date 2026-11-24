import unicodedata
from collections.abc import Callable, Iterable
from typing import Protocol, cast

from opencc import OpenCC
from pydantic import Field

from shenban.records import Record


class CharacterScore(Record):
    errors: int = Field(ge=0)
    reference_characters: int = Field(ge=1)
    cer: float = Field(ge=0)


class ChineseConverter(Protocol):
    def convert(self, text: str) -> str: ...


_converter = cast(Callable[[str], ChineseConverter], OpenCC)("t2s")


def normalize_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text.replace("<p>", "")).casefold()
    normalized = _converter.convert(normalized)
    return "".join(char for char in normalized if not char.isspace() and not unicodedata.category(char).startswith("P"))


def character_errors(reference: str, prediction: str) -> CharacterScore:
    target = normalize_text(reference)
    hypothesis = normalize_text(prediction)
    if not target:
        raise ValueError("规范化后的参考文本不能为空")
    previous = list(range(len(hypothesis) + 1))
    for index, expected in enumerate(target, 1):
        current = [index]
        for position, actual in enumerate(hypothesis, 1):
            current.append(
                min(
                    previous[position] + 1,
                    current[position - 1] + 1,
                    previous[position - 1] + (expected != actual),
                )
            )
        previous = current
    errors = previous[-1]
    return CharacterScore(errors=errors, reference_characters=len(target), cer=errors / len(target))


def aggregate_scores(scores: Iterable[CharacterScore]) -> CharacterScore:
    errors = characters = 0
    for score in scores:
        errors += score.errors
        characters += score.reference_characters
    if not characters:
        raise ValueError("没有可计分的参考文本")
    return CharacterScore(errors=errors, reference_characters=characters, cer=errors / characters)
