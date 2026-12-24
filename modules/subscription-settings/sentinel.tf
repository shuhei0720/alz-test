# アクティビティログを、Microsoft Sentinel のワークスペース（セキュリティ用サブスクリプション）へも送る。
# 切り替え項目 sentinel が有効なときだけ。アクティビティログの取り込みは、Sentinel でも費用が掛からない。
#
# 置き方は activity-log.tf と同じ（上書きで置き、削除のときは DELETE を送る）。sentinel を無効にすると、
# 削除用のリソースがなくなり、そのときに DELETE を送る。

locals {
  sentinel_setting_id = "${var.subscription_id}/providers/Microsoft.Insights/diagnosticSettings/${local.names.sentinel_setting_name}"
  sentinel_workspace  = module.config.platform_resources.sentinel_workspace_id
  sentinel_placements = toset(module.config.toggles.sentinel ? [local.placement] : [])
}

resource "azapi_resource_action" "sentinel_activity_log" {
  for_each = local.sentinel_placements

  type        = "Microsoft.Insights/diagnosticSettings@2021-05-01-preview"
  resource_id = local.sentinel_setting_id
  method      = "PUT"

  body = {
    properties = {
      workspaceId = local.sentinel_workspace
      logs = [
        for category in local.activity_log_categories : { category = category, enabled = true }
      ]
    }
  }

  retry = {
    error_message_regex = distinct(concat(
      module.config.retry.transport, var.retry_errors, ["AuthorizationFailed", "Data sinks can't be reused"]
    ))
  }

  timeouts {
    create = "10m"
    update = "10m"
  }

  # 運用ログへ送る設定（activity-log.tf）の後に置く。ゼロからのデプロイでは、2 本を同じ apply で作る。
  # 同じサブスクリプションへの設定を同時に書かないように、順に作る。
  depends_on = [azapi_resource_action.activity_log]
}

resource "azapi_resource_action" "sentinel_activity_log_off" {
  count = module.config.toggles.sentinel ? 1 : 0

  type        = "Microsoft.Insights/diagnosticSettings@2021-05-01-preview"
  resource_id = local.sentinel_setting_id
  method      = "DELETE"
  when        = "destroy"
}
