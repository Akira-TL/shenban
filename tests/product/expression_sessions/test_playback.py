import io
import shutil
import unittest
import wave
from unittest.mock import patch
from uuid import uuid4

from httpx import Response

from shenban.product.expression_sessions.playback.render import unavailable
from tests.product.expression_sessions.support import ExpressionBody, ExpressionCase


class PlaybackTests(ExpressionCase):
    def setUp(self) -> None:
        super().setUp()
        self.owner = self.registered_child()
        self.expression = self.created(
            self.owner,
            ExpressionBody(
                source="text",
                sceneId=str(self.daily(self.owner).scene_id),
                text="我想喝一杯温水。",
            ),
        )
        self.base = f"/api/v1/expression-sessions/{self.expression.session_id}"

    def preset(self) -> dict[str, str]:
        response = self.owner.client.get(
            f"/api/v1/children/{self.owner.child.child_id}/voices", params={"includePersonal": "false"}
        )
        self.assertEqual(response.status_code, 200, response.text)
        catalogue = response.json()["data"]
        voice = catalogue["voices"][0]
        self.assertEqual(catalogue["selectedVoiceId"], voice["voiceId"])
        return {"voiceId": voice["voiceId"], "voiceVersion": voice["versionId"]}

    def confirm(self, revision: int, text: str = "我想喝一杯温水。") -> int:
        response = self.owner.client.post(
            self.base + "/confirm",
            json={"confirmedText": text, "expectedRevision": revision},
            headers=self.owner.headers(),
        )
        self.assertEqual(response.status_code, 200, response.text)
        return int(response.json()["data"]["confirmedRevision"])

    def event(self, playback_id: str, kind: str, event_id: str | None = None, position: int = 0) -> Response:
        response: Response = self.owner.client.post(
            f"/api/v1/playbacks/{playback_id}/events",
            json={"eventId": event_id or str(uuid4()), "type": kind, "positionMs": position},
            headers=self.owner.headers(),
        )
        return response

    @unittest.skipUnless(shutil.which("espeak-ng"), "本机未安装标准预设合成引擎")
    def test_preset_synthesizes_real_audio_and_records_valid_event_order(self) -> None:
        voice = self.preset()
        target = self.base + "/playbacks"
        body = {**voice, "confirmedRevision": 1, "target": "phone"}
        self.assertEqual(self.owner.client.post(target, json=body, headers=self.owner.headers()).status_code, 409)
        body["confirmedRevision"] = self.confirm(1)
        key = str(uuid4())
        accepted = self.owner.client.post(target, json=body, headers=self.owner.headers(key))
        self.assertEqual(accepted.status_code, 202, accepted.text)
        created = accepted.json()["data"]
        self.assertEqual(created["status"], "requested")
        self.assertEqual(
            self.owner.client.post(target, json=body, headers=self.owner.headers(key)).json()["data"], created
        )
        identifier = created["playbackId"]
        self.assertEqual(self.event(identifier, "started").status_code, 409)
        voice_bytes = self.owner.client.get(created["audioUrl"])
        self.assertEqual(voice_bytes.status_code, 200, voice_bytes.text[:120])
        self.assertEqual(voice_bytes.headers["content-type"], "audio/wav")
        with wave.open(io.BytesIO(voice_bytes.content), "rb") as sound:
            self.assertEqual((sound.getnchannels(), sound.getsampwidth()), (1, 2))
            self.assertGreater(sound.getnframes(), sound.getframerate() // 2)
            self.assertTrue(any(sound.readframes(sound.getnframes())))
            duration_ms = sound.getnframes() * 1000 // sound.getframerate()
        self.assertEqual(self.event(identifier, "paused").status_code, 409)
        started = self.event(identifier, "started")
        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(started.json()["data"]["status"], "playing")
        event_id = str(uuid4())
        paused = self.event(identifier, "paused", event_id, 200)
        self.assertEqual(paused.status_code, 200, paused.text)
        self.assertEqual(paused.json()["data"]["status"], "paused")
        self.assertEqual(self.event(identifier, "paused", event_id, 200).json()["data"], paused.json()["data"])
        self.assertEqual(self.event(identifier, "resumed", event_id, 200).status_code, 409)
        self.assertEqual(self.event(identifier, "resumed", position=200).json()["data"]["status"], "playing")
        self.assertEqual(self.event(identifier, "ended", position=300).status_code, 422)
        ended = self.event(identifier, "ended", position=duration_ms)
        self.assertEqual(ended.json()["data"]["status"], "ended")
        self.assertIsNotNone(ended.json()["data"]["endedAt"])
        self.assertEqual(self.event(identifier, "resumed", position=duration_ms).status_code, 409)
        self.assertEqual(self.owner.client.get(created["audioUrl"]).status_code, 410)

    @unittest.skipUnless(shutil.which("espeak-ng"), "本机未安装标准预设合成引擎")
    def test_old_confirmation_and_unconnected_device_cannot_start_playback(self) -> None:
        voice = self.preset()
        latest = self.confirm(1)
        target = self.base + "/playbacks"
        body = {**voice, "confirmedRevision": latest, "target": "phone"}
        device = self.owner.client.post(
            target,
            json={**body, "target": "device", "deviceId": str(uuid4())},
            headers=self.owner.headers(),
        )
        self.assertEqual(device.status_code, 404)
        self.assertEqual(device.json()["error"]["code"], "RESOURCE_NOT_FOUND")
        accepted = self.owner.client.post(target, json=body, headers=self.owner.headers())
        self.assertEqual(accepted.status_code, 202, accepted.text)
        result = accepted.json()["data"]
        sibling = self.registered_child()
        self.assertIn(sibling.client.get(result["audioUrl"]).status_code, (403, 404))
        self.confirm(latest, "我想先休息。")
        self.assertEqual(self.owner.client.get(result["audioUrl"]).status_code, 409)
        self.assertEqual(self.owner.client.post(target, json=body, headers=self.owner.headers()).status_code, 409)

    @unittest.skipUnless(shutil.which("espeak-ng"), "本机未安装标准预设合成引擎")
    def test_unavailable_audio_cannot_be_marked_as_started_and_can_fail_explicitly(self) -> None:
        body = {**self.preset(), "confirmedRevision": self.confirm(1), "target": "phone"}
        accepted = self.owner.client.post(self.base + "/playbacks", json=body, headers=self.owner.headers())
        self.assertEqual(accepted.status_code, 202, accepted.text)
        request = accepted.json()["data"]
        with patch(
            "shenban.product.expression_sessions.playback.render.PresetRenderer.render", side_effect=unavailable()
        ):
            self.assertEqual(self.owner.client.get(request["audioUrl"]).status_code, 503)
        self.assertEqual(self.event(request["playbackId"], "started").status_code, 409)
        failed = self.event(request["playbackId"], "failed")
        self.assertEqual(failed.status_code, 200, failed.text)
        self.assertEqual(failed.json()["data"]["status"], "failed")
        self.assertIsNone(failed.json()["data"]["startedAt"])
        self.assertEqual(self.owner.client.get(request["audioUrl"]).status_code, 410)
