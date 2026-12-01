import os
import shutil
import socket
import ssl
import subprocess
import tempfile
import time
import unittest
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import httpx

from shenban.product.children.models import ConsentView
from shenban.product.database import utc_now
from shenban.product.errors import ApiModel
from shenban.product.families.invitation_acceptance.models import FamilyInvitationAccepted
from shenban.product.families.invitation_revocations.models import RevokeFamilyInvitation
from shenban.product.families.invitations.resources import (
    CreatedFamilyInvitation,
    CreateFamilyInvitation,
    FamilyInvitationContextView,
)
from shenban.product.families.members.models import FamilyMember
from shenban.product.families.relationships.models import RevokeFamilyRelationship
from shenban.product.identity.models import IdentityResponse, LoginRequest
from shenban.product.organizations.invitations.models import AcceptInvitation
from shenban.product.responses import ApiReply
from tests.product.family_demo.authority import LocalProof
from tests.product.family_demo.workspace import BASE, HOST, RECIPIENT_NAME, REVOCATION_REASON, ROOT, Instance, Manifest

SCRIPTS = ROOT / "scripts/product/family-demo"


def post(client: httpx.Client, path: str, model: ApiModel, key: str | None = None) -> httpx.Response:
    headers = {"Content-Type": "application/json", "Idempotency-Key": key or str(uuid4())}
    return client.post(path, content=model.model_dump_json(by_alias=True).encode(), headers=headers)


def parse_reply[T: ApiModel](response: httpx.Response, status: int, model: type[T]) -> T:
    if response.status_code != status:
        raise AssertionError(f"预期 HTTP {status}，实际 {response.status_code}")
    try:
        return model.model_validate_json(response.content)
    except ValueError:
        raise AssertionError("公开回执不符合指定的数据模型") from None


class LocalFamilyRunTests(unittest.TestCase):
    def test_explicit_private_preparation(self) -> None:
        instance = f"check-{uuid4().hex[:12]}"
        directory = ROOT / "outputs/family-demo" / instance
        command = ["bash", str(SCRIPTS / "demo.sh"), "prepare", "--run", instance]
        refused = subprocess.run(command, capture_output=True, cwd=ROOT)
        self.assertNotEqual(refused.returncode, 0)
        self.assertFalse(directory.exists())
        prepared = subprocess.run([*command, "--synthetic-only"], capture_output=True, cwd=ROOT)
        self.assertEqual(prepared.returncode, 0, "须能建立明确标记的独立合成家庭")
        self.addCleanup(shutil.rmtree, directory)
        manifest = Manifest.model_validate_json((directory / "manifest.json").read_bytes())
        self.assertEqual(manifest.owner.data_origin, "synthetic")
        self.assertNotEqual(manifest.owner.inviter_id, manifest.recipient_id)
        for role in ("owner", "recipient"):
            credential = directory / "private" / f"{role}.credential"
            self.assertEqual(os.stat(credential).st_mode & 0o777, 0o600)
            self.assertFalse(credential.read_bytes().strip() in prepared.stdout + prepared.stderr)
        self.assertNotEqual(subprocess.run([*command, "--synthetic-only"], capture_output=True).returncode, 0)
        (directory / "control.sock").symlink_to(directory / "unused.sock")
        stopped = subprocess.run(["bash", str(SCRIPTS / "stop.sh"), "--run", instance], capture_output=True)
        self.assertNotEqual(stopped.returncode, 0)

    def test_loopback_invitation_and_one_time_acceptance(self) -> None:
        name = f"wire-{uuid4().hex[:12]}"
        directory = BASE / name

        def command(action: str, *options: str) -> subprocess.CompletedProcess[bytes]:
            return subprocess.run(
                ["bash", str(SCRIPTS / "demo.sh"), action, "--run", name, *options],
                capture_output=True,
                cwd=ROOT,
                timeout=30,
            )

        with socket.create_server((HOST, 0)) as left, socket.create_server((HOST, 0)) as right:
            http_port, gateway_port = (sock.getsockname()[1] for sock in (left, right))
        self.assertEqual(
            command(
                "prepare", "--synthetic-only", "--port", str(http_port), "--gateway-port", str(gateway_port)
            ).returncode,
            0,
        )
        self.addCleanup(shutil.rmtree, directory)
        instance = Instance.load(name)
        private = directory / "private"
        manifest = instance.manifest
        log_path = ROOT / "logs/family-demo" / f"{name}.log"
        self.addCleanup(log_path.unlink, missing_ok=True)
        terminal = self.enterContext(tempfile.TemporaryFile(dir=directory))
        proc = subprocess.Popen(
            ["bash", str(SCRIPTS / "start.sh"), "--run", name], cwd=ROOT, stdout=terminal, stderr=terminal
        )

        def shutdown() -> None:
            result = subprocess.run(
                ["bash", str(SCRIPTS / "stop.sh"), "--run", name], capture_output=True, cwd=ROOT, timeout=30
            )
            self.assertEqual(result.returncode, 0)
            self.assertEqual(proc.wait(timeout=10), 0)

        self.addCleanup(shutdown)
        url = f"http://{HOST}:{http_port}"
        owner = self.enterContext(httpx.Client(base_url=url, headers={"Origin": url}, trust_env=False))
        recipient = self.enterContext(httpx.Client(base_url=url, headers={"Origin": url}, trust_env=False))
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not (directory / "control.sock").is_socket():
            self.assertIsNone(proc.poll(), "演示进程提前退出")
            time.sleep(0.05)
        self.assertTrue((directory / "control.sock").is_socket(), "自己的双端口服务未就绪")
        self.assertEqual(owner.get("/health").text, '"synthetic"')
        for path in ("/account", "/family", "/invitations/accept"):
            page = owner.get(path)
            self.assertEqual(page.status_code, 200)
            self.assertIn("/assets/", page.text)
        self.assertEqual(owner.get("/health", headers={"Host": "different.invalid"}).status_code, 403)
        untrusted = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with httpx.Client(base_url=f"https://{HOST}:{gateway_port}", verify=untrusted, trust_env=False) as foreign:
            with self.assertRaises(httpx.ConnectError):
                post(foreign, "/families/context", manifest.owner)
        tls = ssl.create_default_context(cafile=str(private / "gateway.crt"))
        with httpx.Client(base_url=f"https://{HOST}:{gateway_port}", verify=tls, trust_env=False) as gateway:
            self.assertEqual(post(gateway, "/families/context", manifest.owner).status_code, 403)
            gateway.headers["Authorization"] = f"Bearer {instance.settings.guardian_gateway_token}"
            foreign_origin = manifest.owner.model_copy(update={"data_origin": "real"})
            self.assertEqual(post(gateway, "/families/context", foreign_origin).status_code, 403)
        child = manifest.owner.child_id
        path = f"/api/v1/children/{child}"
        sensitive = [
            str(instance.settings.guardian_gateway_token).encode(),
            str(instance.settings.invitation_signing_key).encode(),
        ]
        for role, client in (("owner", owner), ("recipient", recipient)):
            refreshed = command("credential", role)
            self.assertEqual(refreshed.returncode, 0)
            credential = (private / f"{role}.credential").read_text().strip()
            self.assertFalse(credential.encode() in refreshed.stdout + refreshed.stderr)
            login = LoginRequest(credential=credential)
            reply = parse_reply(post(client, "/api/v1/session/login", login), 200, IdentityResponse)
            client.headers["X-CSRF-Token"] = reply.meta.csrf_token
            sensitive.extend(
                (
                    credential.encode(),
                    reply.meta.csrf_token.encode(),
                    client.cookies[instance.settings.cookie_name].encode(),
                )
            )
            self.assertEqual(post(client, "/api/v1/session/login", login).status_code, 401)
        self.assertEqual(parse_reply(recipient.get("/api/v1/me"), 200, IdentityResponse).data.guardian_child_ids, ())
        self.assertEqual(owner.post("/api/v1/children", json={}).status_code, 403)
        consents = parse_reply(owner.get(path + "/consents"), 200, ApiReply[tuple[ConsentView, ...]]).data
        self.assertEqual([(item.purpose, item.data_origin) for item in consents], [("service", "synthetic")])
        context = parse_reply(
            owner.get(path + "/family-invitation-context"), 200, ApiReply[FamilyInvitationContextView]
        ).data
        self.assertTrue(context.available and context.provisional and context.policy_version and context.policy_digest)
        body = CreateFamilyInvitation(
            child_id=child,
            invitee_contact=manifest.contact,
            name=RECIPIENT_NAME,
            role="co_guardian",
            expires_at=utc_now() + timedelta(hours=1),
            policy_version=context.policy_version or "",
            policy_digest=context.policy_digest or "",
        )
        create_path = "/api/v1/family-invitations"
        self.assertEqual(post(owner, create_path, body.model_copy(update={"name": "另一个虚构称呼"})).status_code, 403)
        self.assertEqual(post(owner, create_path, body.model_copy(update={"policy_digest": "0" * 64})).status_code, 409)

        def invite() -> tuple[CreatedFamilyInvitation, str]:
            item = parse_reply(post(owner, create_path, body), 201, ApiReply[CreatedFamilyInvitation]).data
            self.assertEqual(
                (item.status, item.data_origin, item.delivery_status), ("invited", "synthetic", "not_sent")
            )
            location = urlsplit(item.acceptance_path or "")
            self.assertTrue(location.path == "/invitations/accept" and not location.query and not location.netloc)
            token = parse_qs(location.fragment)["token"][0]
            sensitive.append(token.encode())
            return item, token

        def issue(item_id: str, user_id: UUID) -> subprocess.CompletedProcess[bytes]:
            return command("proof", "--synthetic-only", "--invitation-id", item_id, "--user-id", str(user_id))

        first, _ = invite()
        self.assertNotEqual(issue(first.invitation_id, manifest.owner.inviter_id).returncode, 0)
        self.assertNotEqual(issue(str(uuid4()), manifest.recipient_id).returncode, 0)
        self.assertEqual(issue(first.invitation_id, manifest.recipient_id).returncode, 0)
        first_proof = LocalProof.model_validate_json((private / f"proof-{first.invitation_id}.json").read_bytes())
        sensitive.append(first_proof.identity_proof_ref.encode())
        self.assertEqual(
            post(
                owner,
                f"{path}/family-invitations/{first.invitation_id}/revoke",
                RevokeFamilyInvitation(expected_revision=1, reason=REVOCATION_REASON),
            ).status_code,
            200,
        )
        self.assertNotEqual(issue(first.invitation_id, manifest.recipient_id).returncode, 0)
        current, token = invite()
        accept_path = f"/api/v1/invitations/{current.invitation_id}/accept"
        self.assertEqual(
            post(
                recipient, accept_path, AcceptInvitation(token=token, identity_proof_ref=first_proof.identity_proof_ref)
            ).status_code,
            403,
        )
        issued = issue(current.invitation_id, manifest.recipient_id)
        self.assertEqual(issued.returncode, 0)
        proof_file = private / f"proof-{current.invitation_id}.json"
        proof = LocalProof.model_validate_json(proof_file.read_bytes())
        self.assertEqual(proof_file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(
            (proof.invitation_id, proof.user_id, proof.data_origin, proof.policy_digest),
            (current.invitation_id, str(manifest.recipient_id), "synthetic", current.policy_digest),
        )
        sensitive.append(proof.identity_proof_ref.encode())
        acceptance = AcceptInvitation(token=token, identity_proof_ref=proof.identity_proof_ref)
        self.assertEqual(post(owner, accept_path, acceptance).status_code, 403)
        key = str(uuid4())
        accepted = parse_reply(
            post(recipient, accept_path, acceptance, key), 200, ApiReply[FamilyInvitationAccepted]
        ).data
        self.assertEqual(
            (accepted.status, accepted.data_origin, accepted.accepted_by, accepted.scopes),
            ("accepted", "synthetic", str(manifest.recipient_id), ("child.read",)),
        )
        repeated = parse_reply(
            post(recipient, accept_path, acceptance, key), 200, ApiReply[FamilyInvitationAccepted]
        ).data
        self.assertEqual(repeated.relationship_id, accepted.relationship_id)
        self.assertNotEqual(issue(current.invitation_id, manifest.recipient_id).returncode, 0)
        members = parse_reply(owner.get(path + "/family-members"), 200, ApiReply[tuple[FamilyMember, ...]]).data
        self.assertCountEqual([member.role for member in members], ["primary", "co_guardian"])
        self.assertEqual(
            parse_reply(recipient.get("/api/v1/me"), 200, IdentityResponse).data.guardian_child_ids, (str(child),)
        )
        relationship = parse_reply(
            post(
                owner,
                f"{path}/guardian-relationships/{accepted.relationship_id}/revoke",
                RevokeFamilyRelationship(expected_revision=accepted.relationship_revision, reason=REVOCATION_REASON),
            ),
            200,
            ApiReply[FamilyMember],
        ).data
        self.assertEqual(relationship.relationship_status, "revoked")
        self.assertEqual(parse_reply(recipient.get("/api/v1/me"), 200, IdentityResponse).data.guardian_child_ids, ())
        self.assertEqual(recipient.get(path).status_code, 404)
        terminal.seek(0)
        log = log_path.read_bytes()
        output = terminal.read() + log + issued.stdout + issued.stderr
        self.assertFalse(any(secret in output for secret in sensitive))
        for operation in ("context", "prepare", "verify"):
            self.assertIn(f"synthetic /families/{operation} 200".encode(), log)
