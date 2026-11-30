from contextlib import redirect_stdout
from io import StringIO
from stat import S_IMODE

from shenban.product.consents.issuance.cli import main as issue_permission_file
from shenban.product.consents.issuance.models import VerifiedConsentEvidence

from .support import ProductTestCase


class ConsentPermissionFileTests(ProductTestCase):
    def test_trusted_permission_file_is_private_not_overwritten_and_accepted_by_public_api(self) -> None:
        fixture = self.registered_child()
        output = self.root / "consent-permission.json"
        args = [
            "--synthetic-only",
            "--user-id",
            fixture.actor_id,
            "--child-id",
            fixture.child.child_id,
            "--purpose",
            "model_improvement",
            "--output",
            str(output),
        ]
        terminal = StringIO()
        with redirect_stdout(terminal):
            status = issue_permission_file(args, settings=self.settings, clock=lambda: self.now)
        self.assertEqual(status, 0)
        self.assertEqual(S_IMODE(output.stat().st_mode), 0o600)
        evidence = VerifiedConsentEvidence.model_validate_json(output.read_text())
        self.assertNotIn(evidence.evidence_ref, terminal.getvalue())
        with redirect_stdout(StringIO()):
            self.assertEqual(issue_permission_file(args, settings=self.settings, clock=lambda: self.now), 2)
        response = fixture.client.post(
            f"/api/v1/children/{fixture.child.child_id}/consents",
            json={
                "purpose": "model_improvement",
                "policyVersion": evidence.policy_version,
                "evidenceRef": evidence.evidence_ref,
            },
            headers=fixture.headers(),
        )
        self.assertEqual(response.status_code, 201)
