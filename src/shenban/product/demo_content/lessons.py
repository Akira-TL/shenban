from dataclasses import dataclass
from typing import Literal

Theme = Literal["water", "rest", "help"]
LessonKind = Literal["phoneme", "word", "sentence"]


@dataclass(frozen=True)
class ItemDraft:
    theme: Theme
    text: str
    pinyin: str
    phonemes: tuple[str, ...]
    speech: str
    hint: str
    blocks: tuple[str, ...] = ()
    alternatives: tuple[str, ...] = ()


@dataclass(frozen=True)
class LessonDraft:
    key: str
    title: str
    kind: LessonKind
    category: str
    items: tuple[ItemDraft, ...]


LESSONS = (
    LessonDraft(
        "initials",
        "声母连着字来听",
        "phoneme",
        "initials",
        (
            ItemDraft("water", "h", "h", ("h",), "喝。喝水。", "听例字「喝」的开头。示范里会读出整个字。"),
            ItemDraft("rest", "x", "x", ("x",), "休。休息。", "听例字「休」的开头。示范里会读出整个字。"),
            ItemDraft("help", "b", "b", ("b",), "帮。帮忙。", "听例字「帮」的开头。示范里会读出整个字。"),
        ),
    ),
    LessonDraft(
        "finals",
        "韵母连着字来听",
        "phoneme",
        "finals",
        (
            ItemDraft("water", "ui", "ui", ("ui",), "水。杯子里有水。", "听例字「水」里的韵母。示范里会读出整个字。"),
            ItemDraft("rest", "iu", "iu", ("iu",), "休。我们来休息。", "听例字「休」里的韵母。示范里会读出整个字。"),
            ItemDraft("help", "ang", "ang", ("ang",), "帮。愿意帮忙。", "听例字「帮」里的韵母。示范里会读出整个字。"),
        ),
    ),
    LessonDraft(
        "syllables",
        "听喝、休、帮三个字",
        "phoneme",
        "syllables",
        (
            ItemDraft("water", "喝", "hē", ("h", "e"), "喝。", "先听「喝」，也可以用手指一指水杯。"),
            ItemDraft("rest", "休", "xiū", ("x", "iu"), "休。", "先听「休」，也可以说「休息」。"),
            ItemDraft("help", "帮", "bāng", ("b", "ang"), "帮。", "先听「帮」，也可以用文字请人帮忙。"),
        ),
    ),
    LessonDraft(
        "words",
        "日常词语",
        "word",
        "日常表达",
        (
            ItemDraft(
                "water", "喝水", "hē shuǐ", ("h", "e", "sh", "ui"), "喝水。", "想喝水时，可以说出需要或指向水杯。"
            ),
            ItemDraft("rest", "休息", "xiū xi", ("x", "iu", "x", "i"), "休息。", "可以告诉身边的人你想停一会儿。"),
            ItemDraft(
                "help",
                "帮忙",
                "bāng máng",
                ("b", "ang", "m", "ang"),
                "帮忙。",
                "需要帮助时，可以说出或指出想请人做的事。",
            ),
        ),
    ),
    LessonDraft(
        "sentences",
        "拼一拼日常表达",
        "sentence",
        "日常表达",
        (
            ItemDraft(
                "water",
                "我想喝水",
                "wǒ xiǎng hē shuǐ",
                ("uo", "x", "iang", "h", "e", "sh", "ui"),
                "我想喝水。",
                "把需要表达清楚，词块可以重排。",
                ("喝水", "我", "想"),
                ("我想喝水", "我想要喝水", "我口渴了"),
            ),
            ItemDraft(
                "rest",
                "我想休息一下",
                "wǒ xiǎng xiū xi yī xià",
                ("uo", "x", "iang", "x", "iu", "x", "i", "i", "x", "ia"),
                "我想休息一下。",
                "想停一会儿时，可以用自己的说法。",
                ("休息", "我想", "一下"),
                ("我想休息一下", "我想先停一下"),
            ),
            ItemDraft(
                "help",
                "请帮我一下",
                "qǐng bāng wǒ yī xià",
                ("q", "ing", "b", "ang", "uo", "i", "x", "ia"),
                "请帮我一下。",
                "可以先请求帮助，再说明想请对方做什么。",
                ("我", "请", "一下", "帮"),
                ("请帮我一下", "帮我一下", "我需要帮助"),
            ),
        ),
    ),
)
