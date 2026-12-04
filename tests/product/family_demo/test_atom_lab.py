import io
import wave
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import cast
from unittest import TestCase
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from shenban.product.app import mount_product
from shenban.product.devices.adapter import BindRequest, BindResult, PairRequest, StartScan
from shenban.product.devices.atom_lab import AtomLab, mount_atom_lab
from shenban.product.devices.atom_lab.gateway import DISCOVERY_REF, AtomDeviceAdapter
from shenban.product.devices.atom_lab.remote import PROTOCOL, wav
from shenban.product.devices.models import PairingView, ScanView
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

    def test_product_audio_stays_on_board_until_requested(self) -> None:
        self.lab.poll(None, protocol_version=PROTOCOL)
        capture = uuid4()
        deadline = self.now + timedelta(seconds=8)
        self.lab.start_remote(capture, "record", 4000, expires_at=deadline, retain_local=True)
        record = self.lab.poll(None, protocol_version=PROTOCOL)
        self.assertEqual((record.command_id, record.action, record.retain_local), (capture, "record", True))
        self.lab.poll(capture, protocol_version=PROTOCOL, audio_active=True)
        started = self.lab.read_remote(capture)
        assert started is not None
        self.assertEqual(started.started_at, self.now)
        self.lab.stop_remote(capture, keep_pcm=True)
        stop = self.lab.poll(capture, protocol_version=PROTOCOL)
        self.assertEqual((stop.action, stop.keep_pcm), ("stop", True))
        pcm = b"\x01\x00" * 4096
        self.lab.complete(capture, "stopped", b"", len(pcm), sha256(wav(pcm)).hexdigest())
        retained = self.lab.read_remote(capture)
        assert retained is not None
        self.assertEqual(retained.pcm_size, len(pcm))
        self.assertIsNone(retained.pcm)
        upload = uuid4()
        self.lab.start_remote(upload, "upload", 0, expires_at=deadline, source_id=capture)
        submit = self.lab.poll(None, protocol_version=PROTOCOL)
        self.assertEqual((submit.action, submit.source_id), ("upload", capture))
        with self.assertRaises(ProductError):
            self.lab.complete(upload, "completed", b"\x00\x00" * 4096)
        self.lab.complete(upload, "completed", pcm)
        submitted = self.lab.read_remote(capture)
        assert submitted is not None
        self.assertEqual(submitted.pcm, pcm)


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


class AtomDeviceAdapterTests(TestCase):
    def test_lists_workflow_firmware_and_binds_only_after_button_receipt(self) -> None:
        now = datetime(2026, 12, 4, 9, tzinfo=UTC)
        lab = AtomLab(lambda: now)
        deadline = now + timedelta(seconds=30)
        adapter = AtomDeviceAdapter(lab, "test-instance", deadline, b"synthetic-device-key")
        scan = StartScan(
            scan_id=uuid4(),
            child_id=uuid4(),
            session_id=uuid4(),
            platform="web",
            platform_ref=DISCOVERY_REF,
            expires_at=deadline,
        )
        lab.poll(None)
        self.assertEqual(adapter.call("discovery/start", scan, ScanView, now).candidates, ())
        lab.poll(None, protocol_version=PROTOCOL)
        visible = adapter.call("discovery/start", scan, ScanView, now)
        self.assertEqual(visible.candidates, (adapter.device,))
        request = PairRequest(
            scan_id=scan.scan_id,
            pairing_id=uuid4(),
            device_id=visible.candidates[0].device_id,
            protocol_version=PROTOCOL,
            expires_at=deadline,
        )
        started = adapter.call("pairing/start", request, PairingView, now)
        self.assertEqual(started.status, "waiting")
        binding = BindRequest(**request.model_dump(), binding_id=uuid4())
        with self.assertRaises(ProductError):
            adapter.call("pairing/bind", binding, BindResult, now)
        command = lab.poll(None, protocol_version=PROTOCOL)
        self.assertEqual((command.command_id, command.action), (request.pairing_id, "pair"))
        lab.complete(request.pairing_id, "completed", b"")
        confirmed = adapter.call("pairing/status", request, PairingView, now)
        self.assertEqual(confirmed.physical_confirmation_at, now)
        bound = adapter.call("pairing/bind", binding, BindResult, now)
        assert bound.receipt is not None
        self.assertEqual((bound.status, bound.receipt.device.device_id), ("bound", request.device_id))


class AtomProductWorkflowTests(ProductTestCase):
    def test_network_device_uses_normal_scan_pair_and_binding_routes(self) -> None:
        family = self.registered_child()
        child = str(family.child.child_id)
        lab = AtomLab(lambda: self.now)
        adapter = AtomDeviceAdapter(lab, "http-fixture", self.now + timedelta(hours=1), b"fixture-atom-device-secret")
        app = FastAPI()
        mount_product(app, self.settings, lambda: self.now, device_adapter=adapter)
        base = "/api/v1"
        with TestClient(app, base_url="https://testserver") as client:
            client.cookies.update(family.client.cookies)
            workspace = client.get(f"{base}/children/{child}/device-bindings")
            self.assertEqual(workspace.status_code, 200)
            self.assertTrue(workspace.json()["data"]["networkDiscovery"])
            lab.poll(None, protocol_version=PROTOCOL)
            scan = client.post(
                base + "/device-scans",
                json={"childId": child, "platform": "web", "platformRef": DISCOVERY_REF},
                headers=family.headers(),
            )
            self.assertEqual(scan.status_code, 202, scan.text)
            scanned = scan.json()["data"]
            device = scanned["candidates"][0]["deviceId"]
            pair = client.post(
                f"{base}/device-scans/{scanned['scanId']}/pairings",
                json={"deviceId": device},
                headers=family.headers(),
            )
            self.assertEqual(pair.status_code, 202, pair.text)
            identifier = pair.json()["data"]["pairingId"]
            body = {"childId": child, "deviceId": device, "pairingProof": identifier, "protocolVersion": PROTOCOL}
            denied = client.post(base + "/device-bindings", json=body, headers=family.headers())
            self.assertEqual(denied.status_code, 409, denied.text)

            command = lab.poll(None, protocol_version=PROTOCOL)
            self.assertEqual((str(command.command_id), command.action), (identifier, "pair"))
            lab.complete(UUID(identifier), "completed", b"")
            read = client.get(f"{base}/device-pairings/{identifier}")
            self.assertEqual(read.json()["data"]["status"], "confirmed")
            bound = client.post(base + "/device-bindings", json=body, headers=family.headers())
            self.assertEqual(bound.status_code, 201, bound.text)
            binding_id = bound.json()["data"]["bindingId"]
            status = client.get(f"{base}/device-bindings/{binding_id}")
            self.assertEqual(status.json()["data"]["connection"], "connected")
            self.assertEqual(status.json()["data"]["binding"]["childId"], child)
