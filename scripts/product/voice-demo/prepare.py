import argparse
import io
import json
import re
import secrets
import sqlite3
import subprocess
import wave
from contextlib import closing
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from access import AccessManifest, load_access

from scripts.product.demo.ops import private_path
from shenban.product.collections.plans.models import CollectionPlanManifest
from shenban.product.database import ProductSettings, utc_now
from shenban.product.personal_voice.models import VoiceApproval

PLAN = Path("docs/content/demo/v1/collections/voice/plan.json")
SENTENCES = ("我想喝水。", "我想休息一下。", "请帮我一下。")
ENGINE = "openvoice-v2-local"
REFERENCE = "synthetic-mandarin-v1"


def reference_wave(text: str) -> bytes:
    original = subprocess.run(
        ("espeak-ng", "-v", "cmn+f3", "-s", "140", "-a", "85", "-b", "1", "--stdout", "--stdin"),
        input=text.encode("utf-8"),
        capture_output=True,
        check=True,
        timeout=15,
    ).stdout
    pcm = subprocess.run(
        (
            "ffmpeg",
            "-v",
            "error",
            "-i",
            "pipe:0",
            "-af",
            "volume=0.66,apad=pad_dur=0.5",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "pipe:1",
        ),
        input=original,
        capture_output=True,
        check=True,
        timeout=15,
    ).stdout
    result = io.BytesIO()
    with wave.open(result, "wb") as writer:
        writer.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        writer.writeframes(pcm)
    return result.getvalue()


def prepare(directory: Path, settings: ProductSettings, manifest: AccessManifest, port: int) -> Path:
    target = directory / "private" / "voice-gateway"
    if target.exists():
        private_path(target, directory=True)
        private_path(target / "approval.json")
        existing = VoiceApproval.model_validate_json((target / "approval.json").read_bytes())
        if existing.gateway_url != f"https://127.0.0.1:{port}" or existing.expires_at <= utc_now():
            raise ValueError("已有声线演示批准的端口或有效期不同")
        return target
    plan = CollectionPlanManifest.model_validate_json(PLAN.read_bytes())
    database = settings.database_path
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as conn:
        exists = conn.execute(
            "SELECT 1 FROM collection_plan_versions WHERE version_id=? AND kind='voice' AND origin='synthetic'",
            (str(plan.collection_plan_version_id),),
        ).fetchone()
    if exists is None or plan.data_origin != "synthetic" or len(plan.items) != len(SENTENCES):
        raise ValueError("请先用项目脚本发布合成声线采集计划")
    now = utc_now()
    expires = min(manifest.role_expires_at, now + timedelta(hours=24))
    approval = VoiceApproval(
        approval_ref=f"synthetic-voice-{uuid4()}",
        provider=ENGINE,
        gateway_url=f"https://127.0.0.1:{port}",
        data_origin="synthetic",
        plan_version_id=plan.collection_plan_version_id,
        sample_rate=16000,
        minimum_samples=len(SENTENCES),
        minimum_duration_ms=3000,
        safety_policy_ref="synthetic-pcm-validation-v1",
        synthesis_policy_ref=REFERENCE,
        disposal_policy_ref="synthetic-local-delete-v1",
        speaker_verification_policy_ref="synthetic-speaker-evidence-v1",
        approved_at=now,
        expires_at=expires,
    )
    with TemporaryDirectory(prefix=".voice-", dir=target.parent) as temporary:
        staged = Path(temporary) / "voice-gateway"
        staged.mkdir(mode=0o700)
        (staged / "approval.json").write_text(approval.model_dump_json(by_alias=True) + "\n", encoding="utf-8")
        (staged / "gateway-token").write_text(secrets.token_urlsafe(48) + "\n", encoding="ascii")
        samples = staged / "references"
        samples.mkdir(mode=0o700)
        digests = []
        for index, text in enumerate(SENTENCES, 1):
            payload = reference_wave(text)
            (samples / f"{index}.wav").write_bytes(payload)
            digests.append(sha256(payload).hexdigest())
        (staged / "sample-digests.json").write_text(json.dumps(digests) + "\n", encoding="ascii")
        subprocess.run(
            (
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-sha256",
                "-days",
                "3",
                "-nodes",
                "-subj",
                "/CN=Shenban Voice Gateway",
                "-addext",
                "subjectAltName=IP:127.0.0.1",
                "-keyout",
                str(staged / "tls.key"),
                "-out",
                str(staged / "tls.crt"),
            ),
            check=True,
            capture_output=True,
            timeout=20,
        )
        staged.rename(target)
    return target


class Arguments(argparse.Namespace):
    run: str
    port: int


def main() -> None:
    parser = argparse.ArgumentParser(description="只为已有的独立合成实例准备真实音色转换服务")
    parser.add_argument("--run", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args(namespace=Arguments())
    if re.fullmatch(r"[a-z][a-z0-9-]{0,31}", args.run) is None or not 1024 <= args.port <= 65535:
        parser.error("请输入有效的实例名和本机非特权端口")
    instance, manifest = load_access(args.run)
    print(prepare(instance.directory, instance.settings, manifest, args.port))


if __name__ == "__main__":
    main()
