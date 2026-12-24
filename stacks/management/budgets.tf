# 基盤用サブスクリプションの予算。金額は config/settings.yaml の budgets（請求の通貨）。
# 予算は通知するだけで、課金は止めない。

resource "azapi_resource" "budget" {
  for_each = module.config.budgets

  type      = "Microsoft.Consumption/budgets@2026-06-01"
  parent_id = "/subscriptions/${module.config.subscriptions[each.key]}"
  name      = basename(local.resources.budget_ids[each.key])

  body = {
    properties = {
      category  = "Cost"
      amount    = each.value
      timeGrain = "Monthly"
      timePeriod = {
        # 作るときは、その月の初日でなければならない（過去の月は Azure が拒否する）。
        # 作ったあとは変えない（下の ignore_changes）。
        startDate = formatdate("YYYY-MM-01'T'00:00:00Z", plantimestamp())
      }
      notifications = {
        for name, notification in module.config.budget_notifications : name => {
          enabled       = true
          operator      = "GreaterThan"
          threshold     = notification.threshold
          thresholdType = notification.type
          contactEmails = local.contacts.platform_alerts
          locale        = "ja-jp"
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [body.properties.timePeriod]
  }
}
