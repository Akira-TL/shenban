import hmac
import os
from urllib.parse import urlsplit

from fastapi import Request

from shenban.product.errors import ProductError
from shenban.product.gateway import GatewayTransport
from shenban.product.ops_training.models import Binding, Cancel, Dispatch, InputSplit, SchedulerLookup, SchedulerReceipt


def unavailable() -> ProductError:
    return ProductError(503, "TRAINING_SCHEDULER_UNAVAILABLE", "调度结果暂不可核对", retryable=True)


def denied() -> ProductError:
    return ProductError(403, "GRANT_DENIED", "当前凭据不能读取这项运行输入")


def valid_token(value: str | None, *, minimum: int = 1) -> bool:
    return bool(
        value
        and minimum <= len(value) <= 4096
        and value.isascii()
        and value.isprintable()
        and not any(char.isspace() for char in value)
    )


class Scheduler:
    def __init__(
        self,
        url: str | None = None,
        token: str | None = None,
        train_key: str | None = None,
        evaluation_key: str | None = None,
    ) -> None:
        local_url = os.environ.get("SHENBAN_OPS_TRAINING_GATEWAY_URL")
        local_token = os.environ.get("SHENBAN_OPS_TRAINING_GATEWAY_TOKEN")
        if local_url is None and local_token is None:
            local_url = os.environ.get("SHENBAN_OPS_GATEWAY_URL")
            local_token = os.environ.get("SHENBAN_OPS_GATEWAY_TOKEN")
        self.url = url or local_url
        self.token = token or local_token
        self.train_key = train_key or os.environ.get("SHENBAN_OPS_TRAIN_INPUT_TOKEN")
        self.evaluation_key = evaluation_key or os.environ.get("SHENBAN_OPS_VALIDATION_INPUT_TOKEN")
        self.transport = GatewayTransport(self.url, self.token, failure=unavailable, denied=denied)

    def configured(self) -> bool:
        if not self.url or not valid_token(self.token):
            return False
        try:
            parsed = urlsplit(self.url)
            _ = parsed.port
        except ValueError:
            return False
        return (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and "?" not in self.url
            and "#" not in self.url
        )

    def input_configured(self, split: InputSplit) -> bool:
        if not valid_token(self.train_key, minimum=32) or self.train_key in (self.token, self.evaluation_key):
            return False
        if split == "train":
            return True
        return valid_token(self.evaluation_key, minimum=32) and self.evaluation_key != self.token

    def authorize_input(self, request: Request, split: InputSplit) -> None:
        key = self.train_key if split == "train" else self.evaluation_key
        supplied = request.headers.getlist("authorization")
        if (
            request.url.scheme != "https"
            or len(supplied) != 1
            or not supplied[0].isascii()
            or key is None
            or not self.input_configured(split)
            or not hmac.compare_digest(supplied[0], f"Bearer {key}")
        ):
            raise denied()

    def submit(self, message: Dispatch) -> SchedulerReceipt:
        return self.transport.post("training/submit", message, SchedulerReceipt)

    def status(self, binding: Binding) -> SchedulerReceipt | None:
        result = self.transport.post("training/status", binding, SchedulerLookup)
        if result.binding != binding:
            raise unavailable()
        return result.receipt

    def cancel(self, binding: Binding, operation: Cancel) -> SchedulerReceipt:
        if operation.binding != binding:
            raise unavailable()
        return self.transport.post("training/cancel", operation, SchedulerReceipt)
