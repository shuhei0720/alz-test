# 管理グループでの操作の記録（ポリシーやロールの割り当てなど）を、運用ログの保存先へ送る。
# 管理グループの記録は、サブスクリプションのアクティビティログには出ない。
# サブスクリプションのアクティビティログは、Terraform が送る（ADR-0029。modules/subscription-settings）。
# リソースの診断ログは、ポリシーが送る。

locals {
  hierarchy = module.config.hierarchies["root"]
  management_groups = merge(
    { (local.hierarchy.top_id) = local.hierarchy.top_resource_id },
    { for group in local.hierarchy.groups : group.id => group.resource_id },
  )
}

resource "azapi_resource" "management_group_logs" {
  for_each = local.management_groups

  type      = "Microsoft.Insights/diagnosticSettings@2021-05-01-preview"
  parent_id = each.value
  name      = "to-${local.resources.log_analytics_workspace_name}"

  body = {
    properties = {
      workspaceId = azapi_resource.workspace.id
      logs = [
        for category in ["Administrative", "Policy"] : { category = category, enabled = true }
      ]
    }
  }

  # このスタックの ID へのロールの割り当て（bootstrap スタック）は、効くまでに数分かかることがある。
  retry = {
    error_message_regex = concat(module.config.retry.transport, ["AuthorizationFailed"])
  }

  timeouts {
    create = "10m"
  }
}
