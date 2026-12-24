# ハブ VNet のフローログ（ADR-0041）。プロファイルによらず、すべてのハブで取る。
#
# - 置き場所は、接続用サブスクリプションの、Azure が自動で作る Network Watcher（NetworkWatcherRG の
#   NetworkWatcher_<リージョン>）。VNet を作ってから少しの間はまだないので、待ってやり直す
# - 書き込み先は、同じリージョンの、運用ログのリソースグループのストレージ（管理のスタックが作る）
# - Traffic Analytics（切り替え項目 traffic_analytics）は、運用ログのワークスペースへ 60 分ごとに送る
#
# スポークのフローログは、払い出しのスタックが、同じ形で作る（stacks/landing-zones/flow-logs.tf）。

locals {
  network_watcher_group_id = "${local.subscription_id}/resourceGroups/${local.resources.network_watcher.resource_group_name}"
  # 無効のときは、ワークスペースを送らない（null は送られない）。間隔は 0 を送る。一度有効にした後は、
  # 間隔を送らなくても Azure が 0 を返すので、送らないと plan に差分が出続ける（production から free に戻したとき。2026-12-20）。
  traffic_analytics = {
    networkWatcherFlowAnalyticsConfiguration = {
      enabled                  = local.toggles.traffic_analytics
      workspaceResourceId      = local.toggles.traffic_analytics ? local.resources.log_analytics_workspace_id : null
      trafficAnalyticsInterval = local.toggles.traffic_analytics ? 60 : 0
    }
  }
}

resource "azapi_resource" "hub_flow_log" {
  for_each = local.regions

  type      = "Microsoft.Network/networkWatchers/flowLogs@2026-03-01"
  parent_id = "${local.network_watcher_group_id}/providers/Microsoft.Network/networkWatchers/${local.resources.network_watcher.name_prefix}${each.key}"
  name      = "fl-${azapi_resource.hub[each.key].name}"
  location  = each.key
  tags      = local.tags

  body = {
    properties = {
      targetResourceId           = azapi_resource.hub[each.key].id
      storageId                  = each.value.flow_log_storage_account_id
      enabled                    = true
      format                     = { type = "JSON", version = 2 }
      retentionPolicy            = { days = 0, enabled = false }
      flowAnalyticsConfiguration = local.traffic_analytics
    }
  }

  response_export_values = []
  # 最後のコードは、ハブの VNet のほかの操作（サブネットの作成など）と重なったとき。
  retry = {
    error_message_regex = concat(module.config.retry.transport, local.retry_not_ready, ["ParentResourceNotFound", "AnotherOperationInProgress"])
  }
}
