# エージェントの動きの記録（トレース）。だれの問いに、どのモデルとツールで、どう答えたかを、Foundry の画面で追える。
#
# - 会話の中身が入るので、記録の入口（Application Insights）は、チームごとに分ける。見られるのは、そのチームだけ。
#   保存先のワークスペースは 1 つで、料金は、入った量の分だけ
# - 鍵は使わない。プロジェクトの ID で送る
# - コンテナーのエージェントが、自分のコードから送る記録は、エージェントごとの ID で送られる。その ID は、チームが
#   エージェントを作ると、できる。前もって権限を渡せないので、残るのは、Foundry が付ける記録だけ

resource "azapi_resource" "workspace" {
  type      = "Microsoft.OperationalInsights/workspaces@2026-03-01"
  parent_id = var.resource_group_id
  name      = "log-${var.name}-ai-${var.short_name}"
  location  = var.location
  tags      = var.tags

  body = {
    properties = {
      sku             = { name = "PerGB2018" }
      retentionInDays = 30
      # リソース（Application Insights）を見られる人だけが、その分の記録を見られる。
      features = { disableLocalAuth = true, enableLogAccessUsingOnlyResourcePermissions = true }
    }
  }

  response_export_values = []
  retry                  = { error_message_regex = var.retry_errors }
}

resource "azapi_resource" "insights" {
  for_each = var.projects

  type      = "Microsoft.Insights/components@2020-02-02"
  parent_id = var.resource_group_id
  name      = "appi-${var.name}-ai-${each.key}"
  location  = var.location
  tags      = var.tags

  body = {
    kind = "web"
    properties = {
      Application_Type    = "web"
      WorkspaceResourceId = azapi_resource.workspace.id
      IngestionMode       = "LogAnalytics"
      DisableLocalAuth    = true
    }
  }

  response_export_values = ["properties.ConnectionString"]
  retry                  = { error_message_regex = var.retry_errors }
}

resource "azapi_resource" "insights_role" {
  for_each = merge([
    for name, project in var.projects : {
      "${name}/publish" = { project = name, principal = azapi_resource.project[name].output.identity.principalId, type = "ServicePrincipal", role = "monitoring_metrics_publisher" }
      "${name}/read"    = { project = name, principal = project.group_id, type = "Group", role = "log_analytics_reader" }
    }
  ]...)

  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = azapi_resource.insights[each.value.project].id
  name      = uuidv5(local.assignment_namespace, "${azapi_resource.insights[each.value.project].id}/${each.key}")

  body = {
    properties = {
      roleDefinitionId = "${local.role_definition_prefix}/${local.role_ids[each.value.role]}"
      principalId      = each.value.principal
      principalType    = each.value.type
    }
  }

  replace_triggers_refs = ["properties.principalId"]
  retry                 = { error_message_regex = concat(var.retry_errors, local.retry_principal) }
}

# プロジェクトから、記録の入口へのつなぎ。これがあると、Foundry が、すべてのエージェントの動きを残す。
resource "azapi_resource" "traces" {
  for_each = var.projects

  type      = "Microsoft.CognitiveServices/accounts/projects/connections@2026-11-01"
  parent_id = azapi_resource.project[each.key].id
  name      = "traces"

  body = {
    properties = {
      category = "AppInsights"
      authType = "ProjectManagedIdentity"
      target   = azapi_resource.insights[each.key].id
      metadata = {
        ApiType                             = "Azure"
        ResourceId                          = azapi_resource.insights[each.key].id
        ApplicationInsightsConnectionString = azapi_resource.insights[each.key].output.properties.ConnectionString
      }
    }
  }

  schema_validation_enabled = false
  response_export_values    = []
  locks                     = [azapi_resource.foundry.id]
  retry                     = { error_message_regex = concat(var.retry_errors, local.retry_foundry) }

  depends_on = [azapi_resource.insights_role, azapi_resource.project_storage]
}
