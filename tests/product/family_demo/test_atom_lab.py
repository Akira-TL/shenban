import io
import wave
from datetime import UTC, datetime, timedelta
from typing import cast
from unittest import TestCase
from uuid import UUID, uuid4

from fastapi import FastAPI

from shenban.product.devices.atom_lab import AtomLab, mount_atom_lab
from shenban.product.errors import ProductError
from shenban.product.identity import provision_identity
from shenban.product.identity.models import IdentityResponse, Role
from tests.product.support import ProductTestCase


class AtomLabTests(TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 4, 8, tzinfo=UTC)
        self.lab = AtomLab(lambda: self.now)

    def test_requires_device_and_claims_playback_once(self) -> None:
        with self.assertRaises(ProductError) as offline:
            self.lab.submit("play")
        self.assertEqual(offline.exception.code, "DEVICE_OFFLINE")
        self.assertEqual(self.lab.poll(None).action, "idle")
        job = self.lab.submit("play").job
        assert job is not None
        command = self.lab.poll(None)
        self.assertEqual((command.command_id, command.action, command.duration_ms), (job.id, "play", 900))
        self.assertEqual(self.lab.poll(job.id).action, "idle")
        with self.assertRaises(ProductError) as busy:
            self.lab.submit("record")
        self.assertEqual(busy.exception.code, "DEVICE_BUSY")
        self.lab.complete(job.id, "completed", b"")
        self.lab.complete(job.id, "completed", b"")
        current = self.lab.state().job
        assert current is not None
        self.assertEqual(current.status, "completed")
        self.assertFalse(current.audio_available)

    def test_waits_for_stop_and_handles_disconnect(self) -> None:
        self.lab.poll(None)
        queued = self.lab.submit("record").job
        assert queued is not None
        cancelled = self.lab.submit("stop").job
        assert cancelled is not None
        self.assertEqual(cancelled.status, "cancelled")
        self.assertEqual(self.lab.poll(None).action, "idle")

        self.lab.submit("record")
        command = self.lab.poll(None)
        assert command.command_id is not None
        stopping = self.lab.submit("stop").job
        assert stopping is not None
        self.assertEqual(stopping.status, "stopping")
        self.assertEqual(self.lab.poll(command.command_id).action, "stop")
        self.now += timedelta(seconds=30)
        uncertain = self.lab.state()
        assert uncertain.job is not None
        self.assertFalse(uncertain.online)
        self.assertEqual(uncertain.job.status, "unknown")
        self.assertEqual(self.lab.poll(command.command_id).action, "stop")
        self.lab.complete(command.command_id, "stopped", b"")
        stopped = self.lab.state().job
        assert stopped is not None
        self.assertEqual(stopped.status, "stopped")

    def test_retains_only_current_valid_pcm_at_the_hardware_sample_rate(self) -> None:
        self.lab.poll(None)
        self.lab.submit("record")
        command = self.lab.poll(None)
        assert command.command_id is not None
        with self.assertRaises(ProductError):
            self.lab.complete(uuid4(), "completed", b"\x01\x00")
        with self.assertRaises(ProductError):
            self.lab.complete(command.command_id, "completed", b"\x01")
        samples = b"\x00\x00\x01\x00\xff\xff"
        self.lab.complete(command.command_id, "completed", samples)
        self.lab.complete(command.command_id, "completed", b"\x02\x00")
        recorded = self.lab.state().job
        assert recorded is not None
        self.assertEqual(recorded.sample_count, 3)
        with wave.open(io.BytesIO(self.lab.audio(command.command_id))) as recording:
            self.assertEqual(
                (recording.getframerate(), recording.getnchannels(), recording.getsampwidth()), (16_000, 1, 2)
            )
            self.assertEqual(recording.readframes(3), samples)
        self.now += timedelta(minutes=2)
        with self.assertRaises(ProductError):
            self.lab.audio(command.command_id)

    def test_discards_pcm_when_a_stop_request_races_device_completion(self) -> None:
        self.lab.poll(None)
        self.lab.submit("record")
        command = self.lab.poll(None)
        assert command.command_id is not None
        self.lab.submit("stop")
        self.lab.complete(command.command_id, "completed", b"\x01\x00")
        job = self.lab.state().job
        assert job is not None
        self.assertEqual(job.status, "completed")
        self.assertFalse(job.audio_available)


class AtomLabHttpTests(ProductTestCase):
    def test_browser_and_device_use_separate_credentials_and_exchange_pcm(self) -> None:
        owner = provision_identity(self.settings, "合成设备联测", (Role.GUARDIAN,), clock=lambda: self.now)
        page = self.root / "index.html"
        page.write_text("<h1>远端设备联测</h1>", encoding="utf-8")
        token = "test_atom_echo_device_credential_20261204"
        url = "/api/v1/atom-lab"
        browser = self.client()
        mount_atom_lab(cast(FastAPI, browser.app), self.settings, UUID(owner.user_id), token, page, lambda: self.now)
        with browser:
            self.assertEqual(browser.get("/atom-lab").status_code, 200)
            self.assertEqual(browser.get(f"{url}/state").status_code, 401)
            unauthorized = browser.post(f"{url}/device/poll", json={"runningId": None})
            self.assertEqual(unauthorized.status_code, 401)

            login = browser.post("/api/v1/session/login", json={"credential": owner.credential})
            self.assertEqual(login.status_code, 200)
            proof = IdentityResponse.model_validate_json(login.content)
            browser_headers = {"X-CSRF-Token": proof.meta.csrf_token}
            device_headers = {"Authorization": f"Bearer {token}"}
            self.assertEqual(browser.post(f"{url}/actions", json={"action": "record"}).status_code, 403)

            heartbeat = browser.post(f"{url}/device/poll", headers=device_headers, json={"runningId": None})
            self.assertEqual(heartbeat.json()["action"], "idle")
            queued = browser.post(f"{url}/actions", headers=browser_headers, json={"action": "record"})
            self.assertEqual(queued.json()["job"]["status"], "queued")
            poll = browser.post(f"{url}/device/poll", headers=device_headers, json={"runningId": None})
            command = poll.json()
            self.assertEqual((command["action"], command["durationMs"]), ("record", 4000))
            receipt = browser.post(
                f"{url}/device/result/{command['commandId']}",
                headers={**device_headers, "X-Atom-Result": "completed", "Content-Type": "application/octet-stream"},
                content=b"\x00\x00\x01\x00\xff\xff",
            )
            self.assertEqual(receipt.status_code, 204)
            state = browser.get(f"{url}/state").json()
            self.assertEqual(state["job"]["sampleCount"], 3)
            audio = browser.get(f"{url}/audio/{command['commandId']}")
            self.assertEqual(audio.headers["content-type"], "audio/wav")
            self.assertEqual(audio.headers["cache-control"], "no-store")
