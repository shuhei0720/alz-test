# サブスクリプションごとの共通の設定（Defender for Cloud、アクティビティログの送信、サービス正常性の通知）。
# 管理用とセキュリティ用のサブスクリプションに設定する。
#
# 設定は、そのサブスクリプションを受け持つスタックが行う。接続用は connectivity スタック、
# 払い出したサブスクリプションは landing-zones スタック。
# ID 用のサブスクリプション（省略できる）には、まだ置いていない（docs/design/DES-004-management.md の 6 章）。

locals {
  subscriptions = {
    for name in ["management", "security"] : name => "/subscriptions/${module.config.subscriptions[name]}"
  }
}

# セキュリティ用サブスクリプションに要る登録（管理用は、main.tf でまとめて登録する）。
# 共通の設定に要るものと、Sentinel を有効にするときは、そのワークスペース（sentinel.tf）に要るもの。
# Sentinel を有効にすると、Azure がワークスペースにソリューションを入れるので、
# Microsoft.OperationsManagement も要る（ないと有効にできない。実環境で確かめた）。
# AMBA を有効にするときは、アラート処理ルール（modules/subscription-settings/amba.tf）に
# Microsoft.AlertsManagement も要る（ないと MissingSubscriptionRegistration で断られる。実環境で確かめた）。
resource "azapi_resource_action" "security_provider" {
  for_each = toset(concat(
    ["Microsoft.Insights", "Microsoft.Security"],
    local.sentinel ? ["Microsoft.OperationalInsights", "Microsoft.OperationsManagement", "Microsoft.SecurityInsights"] : [],
    local.toggles.amba ? ["Microsoft.AlertsManagement"] : [],
  ))

  type        = "Microsoft.Resources/subscriptions@2021-04-01"
  resource_id = local.subscriptions["security"]
  action      = "providers/${each.key}/register"
  method      = "POST"
}

module "subscription_settings" {
  for_each = local.subscriptions

  source          = "../../modules/subscription-settings"
  config_dir      = "${path.root}/../../config"
  subscription_id = each.value
  retry_errors    = local.retry_not_ready

  # アクティビティログの送り先は、このスタックが作るワークスペース（運用ログと Sentinel）。
  depends_on = [
    azapi_resource_action.provider,
    azapi_resource_action.security_provider,
    azapi_resource.workspace,
    azapi_resource.sentinel,
  ]
}
