# サービス正常性の通知。Azure 側の障害、計画メンテナンス、正常性とセキュリティの勧告、サービスの終了予告を、
# メールで知らせる。アラートのルールにも通知にも、費用は掛からない。
#
# ルールは、見張るサブスクリプションの中に置く決まりなので、サブスクリプションごとに 1 組ずつ作る。
# 通知先は、基盤用のサブスクリプションなら基盤の担当、払い出したサブスクリプションならその責任者。
# 基盤の担当には、払い出したサブスクリプションの分は届かない（同じ知らせが、払い出しの数だけ届くのを避ける）。

locals {
  service_health_emails = var.owner == null ? module.config.contacts.platform_alerts : [var.owner]
}

resource "azapi_resource" "service_health_group" {
  type      = "Microsoft.Resources/resourceGroups@2025-04-01"
  parent_id = var.subscription_id
  name      = local.names.service_health_resource_group_name
  location  = module.config.primary_region
  tags      = module.config.tags

  body = {}

  retry = { error_message_regex = concat(module.config.retry.transport, var.retry_errors) }
}

resource "azapi_resource" "service_health_action_group" {
  type      = "Microsoft.Insights/actionGroups@2023-01-01"
  parent_id = azapi_resource.service_health_group.id
  name      = local.names.service_health_action_group_name
  location  = "global"
  tags      = module.config.tags

  body = {
    properties = {
      enabled = true
      # 12 文字まで。メールの件名と SMS に出る。AMBA のアラートにも使う（amba.tf）。
      groupShortName = "alerts"
      emailReceivers = [
        for index, address in local.service_health_emails : {
          name                 = "service-health-${index + 1}"
          emailAddress         = address
          useCommonAlertSchema = true
        }
      ]
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, var.retry_errors) }
}

# 種類（障害、メンテナンスなど）では絞らない。新しい種類が増えても届く。
resource "azapi_resource" "service_health_alert" {
  type      = "Microsoft.Insights/activityLogAlerts@2026-01-01"
  parent_id = azapi_resource.service_health_group.id
  name      = local.names.service_health_alert_name
  location  = "global"
  tags      = module.config.tags

  body = {
    properties = {
      enabled     = true
      description = "このサブスクリプションに関係する、サービス正常性の知らせ（障害、計画メンテナンス、勧告、終了予告）が出た。"
      scopes      = [var.subscription_id]
      condition = {
        allOf = [{ field = "category", equals = "ServiceHealth" }]
      }
      actions = {
        actionGroups = [{ actionGroupId = azapi_resource.service_health_action_group.id }]
      }
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, var.retry_errors) }
}
