from tests.product.support import ProductTestCase


class SceneCatalogTests(ProductTestCase):
    def test_source_catalog_and_basic_expressions_are_public_without_child_data(self) -> None:
        with self.client() as client:
            response = client.get("/api/v1/scenes/system")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-store")
            scenes = response.json()["data"]
            self.assertEqual(
                [item["name"] for item in scenes],
                ["日常交流", "在学校", "在家里", "去购物", "去医院", "在公园", "乘坐交通", "就餐"],
            )
            self.assertEqual(scenes[0]["phrases"], ["我想喝水", "我想上厕所", "我有点累", "我想玩这个"])
            self.assertTrue(all(item["source"] == "system" and item["childId"] is None for item in scenes))
            basic = client.get("/api/v1/scenes/basic-phrases")
            self.assertEqual(basic.status_code, 200)
            self.assertEqual(basic.json()["data"], ["我想喝水", "我想休息", "请帮帮我", "我不舒服"])
