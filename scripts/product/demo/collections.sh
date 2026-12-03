#!/usr/bin/env bash
set -euo pipefail
umask 077

fail() {
  printf '%s\n' "$1" >&2
  exit 2
}

[[ $# -eq 3 && "${1:-}" == --synthetic-only && "${2:-}" == --database && -n "${3:-}" ]] ||
  fail '请使用 scripts/product/demo/collections.sh --synthetic-only --database <私有演示实例的 product.sqlite3>'

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd -P)"
cd -- "$root"
database="$(realpath -ms -- "$3")"
instance="$(dirname -- "$database")"
[[ "$(dirname -- "$instance")" == "$root/outputs/family-demo" &&
  "$(basename -- "$database")" == product.sqlite3 ]] ||
  fail '请选择 outputs/family-demo 下已准备的独立演示实例。'
[[ -f "$database" && -O "$database" && -O "$instance" &&
  "$(realpath -e -- "$database")" == "$database" &&
  "$(stat -c %a -- "$database")" == 600 && "$(stat -c %a -- "$instance")" == 700 ]] ||
  fail '演示实例须为当前用户的实际私有目录，目录权限须为 0700，资料库权限须为 0600。'
[[ ! "$database" -ef "$root/outputs/product/state.sqlite3" ]] || fail '演示入口要求使用独立的私有资料库。'

materials="$root/docs/content/demo/v1/collections"
export PYTHONDONTWRITEBYTECODE=1
uv run --no-cache --offline --frozen --no-sync python - "$root" "$database" "$materials" <<'PY'
import sqlite3
from contextlib import closing
from pathlib import Path
from sys import argv

from shenban.product.collections.plans.models import CollectionPlanApproval, CollectionPlanManifest
from shenban.product.collections.plans.sources import resolve_items
from shenban.product.collections.sample_quality.models import QualityPolicy, QualityPolicyApproval
from shenban.product.contents.importer import EVIDENCE_LIMIT, MANIFEST_LIMIT
from shenban.product.contents.storage import object_root, read_file
from shenban.product.database import ProductSettings, utc_now
from shenban.product.demo_content.publish import demo_database
from shenban.product.errors import ProductError
from shenban.product.recovery.ledger import RecoveryError

root, database, materials = map(Path, argv[1:])
try:
    selected = demo_database(root, database)
    storage = object_root(ProductSettings(database_path=selected, allow_synthetic_data=True))
    now = utc_now()
    with closing(sqlite3.connect(f"{selected.as_uri()}?mode=ro", uri=True)) as connection:
        connection.execute("BEGIN")
        for kind in ("recognition", "voice"):
            directory = materials / kind
            plan = CollectionPlanManifest.model_validate_json(read_file(directory / "plan.json", MANIFEST_LIMIT))
            plan_review = CollectionPlanApproval.model_validate_json(
                read_file(directory / "plan-approval.json", EVIDENCE_LIMIT)
            )
            quality = QualityPolicy.model_validate_json(
                read_file(directory / "quality-policy.json", MANIFEST_LIMIT)
            )
            quality_review = QualityPolicyApproval.model_validate_json(
                read_file(directory / "quality-approval.json", EVIDENCE_LIMIT)
            )
            expected = (kind, "synthetic")
            if (
                (plan.kind, plan.data_origin) != expected
                or (quality.kind, quality.data_origin) != expected
                or plan_review.plan != plan
                or quality_review.policy != quality
                or (plan.quality_policy_ref, plan.quality_policy_version) != (quality.policy_ref, quality.version)
                or plan.locale.casefold() != quality.locale.casefold()
            ):
                raise SystemExit(f"{kind} 的采集计划、用途和质量规则须与对应的合成审核材料一致。")
            for review in (plan_review, quality_review):
                if review.expires_at is None or not review.reviewed_at <= now < review.expires_at:
                    raise SystemExit(f"{kind} 的合成演示审核材料当前不在有效期内。")
            resolve_items(connection, storage, plan, now)
except ProductError as error:
    raise SystemExit(error.message) from None
except (OSError, ValueError, sqlite3.Error, RecoveryError):
    raise SystemExit("无法核对合成资料库或采集材料，请检查实例路径、演示清单及已上架内容。") from None
PY

export SHENBAN_PRODUCT_DATABASE="$database"
export SHENBAN_ALLOW_SYNTHETIC_DATA=1
for kind in recognition voice; do
  directory="$materials/$kind"
  "$root/scripts/product/sample-quality.sh" publish "$directory/quality-policy.json" "$directory/quality-approval.json"
done
for kind in recognition voice; do
  directory="$materials/$kind"
  "$root/scripts/product/collection-plans.sh" publish "$directory/plan.json" "$directory/plan-approval.json"
done
