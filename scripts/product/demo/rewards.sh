#!/usr/bin/env bash
set -euo pipefail
umask 077

fail() {
  printf '%s\n' "$1" >&2
  exit 2
}

[[ ($# -eq 2 || $# -eq 3) && "${1:-}" == --synthetic-only && -n "${2:-}" ]] ||
  fail '用法：scripts/product/demo/rewards.sh --synthetic-only <私有演示实例目录> [已发布的合成训练版本标识]'

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
cd -- "$root"
source_dir="$root/docs/content/demo/v1/rewards"
instance="$(realpath -ms -- "$2")"
case "$instance" in
  "$root"/outputs/*) ;;
  *) fail '请选择项目 outputs 下的私有演示实例目录。' ;;
esac
[[ -d "$instance" && -O "$instance" && "$(realpath -e -- "$instance")" == "$instance" &&
  "$(stat -c %a -- "$instance")" == 700 ]] ||
  fail '演示实例须由当前用户持有，目录权限须为 0700，路径须为实际目录。'
[[ "$(realpath -e -- "$source_dir")" == "$source_dir" ]] || fail '演示奖励源目录无法核对。'

target="$instance/rewards"
[[ ! -e "$target" && ! -L "$target" ]] || fail '该实例已有奖励目录，请沿用或选择新私有实例。'

assets=(companion.png hat.png scarf.png background.png badge-first.png badge-days.png)
for filename in policy.json "${assets[@]}"; do
  source_file="$source_dir/$filename"
  [[ -f "$source_file" && ! -L "$source_file" && -s "$source_file" ]] ||
    fail "缺少有效的演示奖励文件 $filename。"
done

stage="$(mktemp -d -- "$instance/.reward-copy.XXXXXXXX")"
trap 'rm -rf -- "$stage"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
install -m 700 -d -- "$stage/assets"
install -m 600 -- "$source_dir/policy.json" "$stage/policy.json"
for filename in "${assets[@]}"; do
  install -m 600 -- "$source_dir/$filename" "$stage/assets/$filename"
done

PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync python - "$stage" "${3:-}" <<'PY'
from datetime import UTC, datetime
from pathlib import Path
from sys import argv
from uuid import UUID

from shenban.product.report_authority.policy import load_approval_document
from shenban.product.rewards.assets import read_asset
from shenban.product.rewards.policy import RewardApprovals

directory = Path(argv[1])
policy_file = directory / "policy.json"
try:
    policies = load_approval_document(policy_file, RewardApprovals).policies
except (OSError, ValueError):
    raise SystemExit("演示奖励配置未通过服务端规则契约。") from None
if not policies or any(policy.data_origin != "synthetic" for policy in policies):
    raise SystemExit("奖励目录仅接受合成资料规则。")
now = datetime.now(UTC)
if not any(policy.valid_at(now) for policy in policies):
    raise SystemExit("当前没有处于有效期内的合成奖励规则。")
if argv[2]:
    try:
        version_id = UUID(argv[2])
        policy, = policies
        if not version_id.int or policy.training is None:
            raise ValueError
        training = policy.training
        if training.content_version_ids != (version_id,):
            training = training.model_copy(update={"content_version_ids": (version_id,)})
            policy = policy.model_copy(update={"version": f"{policy.version}-{version_id}", "training": training})
            body = RewardApprovals(policies=(policy,)).model_dump_json(by_alias=True, indent=2)
            RewardApprovals.model_validate_json(body)
            policy_file.write_text(body + "\n", encoding="utf-8")
    except ValueError:
        raise SystemExit("请提供已发布的合成训练课程版本标识。") from None
for policy in policies:
    for asset in policy.assets:
        if read_asset(directory / "assets", asset) is None:
            raise SystemExit(f"演示奖励素材无法读取：{asset.filename}。")
PY

mv -T -n -- "$stage" "$target"
[[ ! -d "$stage" ]] || fail '另一进程已建立该实例的奖励目录。'
trap - EXIT INT TERM

printf 'export SHENBAN_REWARD_APPROVALS_PATH=%q\n' "$target/policy.json"
printf 'export SHENBAN_REWARD_ASSETS_DIR=%q\n' "$target/assets"
