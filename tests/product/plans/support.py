from functools import cached_property
from typing import NotRequired, TypedDict
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from shenban.product.contents.models import CompletionPolicy, Origin
from shenban.product.contents.package import ContentPackage
from tests.product.contents.support import CatalogCase
from tests.product.support import ProductTestCase


class TaskBody(TypedDict):
    planTaskId: NotRequired[str]
    name: str
    contentVersionId: str
    weekdayMask: int
    days: int
    minutesPerDay: int
    completionPolicyId: NotRequired[str]


class PlanFields(TypedDict):
    goal: str
    startDate: str
    endDate: str
    timezone: str
    tasks: list[TaskBody]


class CreateBody(PlanFields):
    derivedFrom: NotRequired[str]


class ReplaceBody(PlanFields):
    expectedRevision: int


class PlanRouteCase(ProductTestCase):
    @cached_property
    def plan_app(self) -> FastAPI:
        app = super().client().app
        assert isinstance(app, FastAPI)
        return app

    def client(self) -> TestClient:
        return TestClient(self.plan_app, base_url="https://testserver")

    def plan_body(self, *tasks: TaskBody) -> CreateBody:
        return {
            "goal": "每周进行绘本练习",
            "startDate": "2026-12-02",
            "endDate": "2026-12-31",
            "timezone": "Asia/Shanghai",
            "tasks": list(tasks),
        }

    def replacement(self, revision: int, *tasks: TaskBody, goal: str = "调整绘本练习安排") -> ReplaceBody:
        return {
            "expectedRevision": revision,
            "goal": goal,
            "startDate": "2026-12-04",
            "endDate": "2026-12-31",
            "timezone": "Asia/Shanghai",
            "tasks": list(tasks),
        }


class PlanCase(CatalogCase, PlanRouteCase):
    def setUp(self) -> None:
        super().setUp()
        self.owner = self.registered_child()
        self.child_plans = f"/api/v1/children/{self.owner.child.child_id}/plans"

    def training_book(
        self, number: int, *, content_id: UUID | None = None, version: int = 1, origin: Origin = "synthetic"
    ) -> ContentPackage:
        book = self.book(number, content_id, version)
        policy = CompletionPolicy(
            completion_policy_id=uuid4(),
            required_item_ids=tuple(page.page_id for page in book.pages),
            skippable_item_ids=(),
            condition="逐页完成本版本的练习",
        )
        return book.model_copy(update={"completion_policy": policy, "data_origin": origin})

    def task(self, book: ContentPackage, *, name: str = "练习问候", minutes: int = 5) -> TaskBody:
        return {
            "name": name,
            "contentVersionId": str(book.version_id),
            "weekdayMask": 21,
            "days": 3,
            "minutesPerDay": minutes,
        }
