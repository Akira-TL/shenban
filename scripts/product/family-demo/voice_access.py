from pathlib import Path

from scripts.product.demo.ops import private_path
from shenban.product.personal_voice.gateway import APPROVAL_VARIABLE, LOCAL_CA_VARIABLE, TOKEN_VARIABLE


def voice_environment(instance: Path) -> dict[str, str]:
    directory = instance / "private" / "voice-gateway"
    if not directory.exists() and not directory.is_symlink():
        return {}
    private_path(directory, directory=True)
    approval, token, ca = (directory / name for name in ("approval.json", "gateway-token", "tls.crt"))
    for file in (approval, token, ca):
        private_path(file)
    secret = token.read_text(encoding="ascii").strip()
    if len(secret) < 32 or not secret.isprintable() or any(character.isspace() for character in secret):
        raise ValueError("合成声线网关凭证无效")
    return {APPROVAL_VARIABLE: str(approval), TOKEN_VARIABLE: secret, LOCAL_CA_VARIABLE: str(ca)}
