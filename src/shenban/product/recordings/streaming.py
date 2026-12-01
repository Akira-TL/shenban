import os
from collections.abc import Iterator

from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.recordings.files import PrivateAudio, open_recording
from shenban.product.recordings.models import RecordingAuthorization
from shenban.product.recordings.ranges import ByteRange, byte_range

BLOCK_BYTES = 16384


class MediaStreamAborted(RuntimeError):
    pass


class PreparedMedia:
    def __init__(
        self,
        service: RecordingMediaAccess,
        session: ActiveSession,
        authorization: RecordingAuthorization,
        range_header: str | None,
    ) -> None:
        self.service, self.session, self.authorization = service, session, authorization
        self.audio: PrivateAudio = open_recording(service.settings, authorization.record)
        try:
            self.selection: ByteRange = byte_range(range_header, authorization.record.view.byte_size)
            os.lseek(self.audio.descriptor, self.selection.start, os.SEEK_SET)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        self.audio.close()

    def chunks(self) -> Iterator[bytes]:
        remaining = self.selection.length
        try:
            while remaining:
                try:
                    record = self.service.revalidate(self.authorization.permit, self.session)
                    self.audio.validate(record)
                    block = os.read(self.audio.descriptor, min(BLOCK_BYTES, remaining))
                    if not block:
                        raise MediaStreamAborted("录音流在实际读取完成前中断")
                except (ProductError, OSError) as error:
                    raise MediaStreamAborted("录音流的会话、授权或文件已失效") from error
                remaining -= len(block)
                yield block
        finally:
            self.close()


class RecordingStreamResponse(StreamingResponse):
    def __init__(self, prepared: PreparedMedia) -> None:
        self.prepared = prepared
        selection, view = prepared.selection, prepared.authorization.record.view
        headers = {
            "Cache-Control": "no-store",
            "Accept-Ranges": "bytes",
            "Content-Length": str(selection.length),
            "X-Content-Type-Options": "nosniff",
        }
        if selection.partial:
            headers["Content-Range"] = f"bytes {selection.start}-{selection.end}/{view.byte_size}"
        super().__init__(
            prepared.chunks(),
            status_code=206 if selection.partial else 200,
            media_type=view.mime,
            headers=headers,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.prepared.close()
