from fastapi import APIRouter

from shenban.product.access import ProductAccess
from shenban.product.notifications.staging import stage_plan_delivery as stage_plan_delivery


def mount_notifications(router: APIRouter, access: ProductAccess) -> None:
    from shenban.product.notifications.routes import mount_notifications as mount

    mount(router, access)
