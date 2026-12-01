from dataclasses import dataclass
from datetime import datetime
from uuid import NAMESPACE_URL, UUID, uuid5

from shenban.product.scenes.models import SceneView


@dataclass(frozen=True)
class SystemScene:
    key: str
    name: str
    phrases: tuple[str, ...]

    @property
    def scene_id(self) -> UUID:
        return uuid5(NAMESPACE_URL, f"shenban:expression-scene:v1:{self.key}")


SYSTEM_SCENES = (
    SystemScene("daily", "日常交流", ("我想喝水", "我想上厕所", "我有点累", "我想玩这个")),
    SystemScene("school", "在学校", ("老师好", "我想上厕所", "我没有听懂", "请再说一次")),
    SystemScene("home", "在家里", ("我回来了", "我想休息", "请帮帮我", "我想喝水")),
    SystemScene("shop", "去购物", ("我想买这个", "这个多少钱", "请帮帮我", "谢谢")),
    SystemScene("hospital", "去医院", ("我不舒服", "这里疼", "我需要帮助", "我有点害怕")),
    SystemScene("park", "在公园", ("我想玩这个", "我想休息", "请等一下", "我们一起玩")),
    SystemScene("travel", "乘坐交通", ("我要下车", "请等一下", "我找不到路", "请帮帮我")),
    SystemScene("meal", "就餐", ("我饿了", "我想喝水", "我吃饱了", "我不想吃这个")),
)
BASIC_PHRASES = ("我想喝水", "我想休息", "请帮帮我", "我不舒服")
CATALOG_ACTOR = uuid5(NAMESPACE_URL, "shenban:expression-scene:catalog")


def system_views(created_at: datetime) -> tuple[SceneView, ...]:
    return tuple(
        SceneView(
            scene_id=item.scene_id,
            child_id=None,
            name=item.name,
            phrases=item.phrases,
            source="system",
            revision=1,
            created_at=created_at,
            updated_at=created_at,
            created_by=CATALOG_ACTOR,
            data_origin="real",
        )
        for item in SYSTEM_SCENES
    )
