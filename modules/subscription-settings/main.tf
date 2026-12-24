# サブスクリプションごとに 1 つずつ置く、共通の設定。サブスクリプション 1 つ分。
#
# - Defender for Cloud の、脅威を検知するプラン（有料）と通知先（defender.tf）
# - アクティビティログを、運用ログの保存先へ送る設定（activity-log.tf）
# - サービス正常性の通知（service-health.tf）
# - AMBA のアラートの置き場所と、その通知（amba.tf。切り替え項目 amba が有効なときだけ）
#
# 設定するのは、そのサブスクリプションを受け持つスタック（management、connectivity、landing-zones）。
# ポリシーの修復には任せない。何を設定するかが plan に出て、削除のときに元へ戻せる
# （docs/adr/ADR-0016-defender-for-cloud.md、docs/adr/ADR-0029-subscription-settings-by-terraform.md）。

module "config" {
  source     = "../config"
  config_dir = var.config_dir
}

locals {
  names     = module.config.platform_resources.subscription_settings
  workspace = module.config.platform_resources.log_analytics_workspace_id

  # 置き直しの番号。Defender for Cloud のプランと通知先、アクティビティログを送る設定は、上書きで置く。
  # 外から消されたり変えられたりしても、plan の差分には出ない（見つけるのは、毎日の実環境テスト）。
  # 置き直すときは、この番号を 1 つ上げる。どのサブスクリプションでも、次の実行で置き直す
  # （docs/operations/OPS-003-operations.md）。
  placement = "1"
}
