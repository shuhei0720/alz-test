# サブスクリプションごとの共通の設定（Defender for Cloud、アクティビティログの送信、サービス正常性の通知）。
# 接続用サブスクリプションに設定する。

module "subscription_settings" {
  source          = "../../modules/subscription-settings"
  config_dir      = "${path.root}/../../config"
  subscription_id = local.subscription_id
  retry_errors    = local.retry_not_ready

  depends_on = [azapi_resource_action.provider]
}
