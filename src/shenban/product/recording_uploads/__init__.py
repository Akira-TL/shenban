from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import APIRouter

    from shenban.product.access import ProductAccess

__all__ = ["mount_recording_uploads"]


def mount_recording_uploads(router: "APIRouter", access: "ProductAccess") -> None:
    from shenban.product.recording_uploads.routes import mount_recording_uploads as mount

    mount(router, access)
