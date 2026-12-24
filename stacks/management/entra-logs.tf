# Entra ID のログ（監査ログ、サインインログ）を、ワークスペースへ送る診断設定。
#
# テナント全体の設定で、テナントに 1 つしかない範囲（/providers/Microsoft.aadiam）にある。このスタックの ID は、
# 種まきが与えた、その範囲だけの共同作成者のロールで書く（docs/operations/OPS-001-initial-setup.md）。
# 送る種類は config/logging.yaml の entra_id_logs。Sentinel が有効なら、Sentinel のワークスペースへも送る。
# 基盤を削除すると、設定も消える（送り先のワークスペースがなくなる）。

locals {
  # Entra ID の診断設定の種類。schemas/logging.schema.json の entra_id_logs と同じ（tests/unit/test_config.py が確かめる）。
  # Azure は、送らない種類も返す。全部を書き、送るものだけを有効にする（減らしたときも、差分として反映できる）。
  entra_id_log_categories = [
    "AuditLogs",
    "SignInLogs",
    "NonInteractiveUserSignInLogs",
    "ServicePrincipalSignInLogs",
    "ManagedIdentitySignInLogs",
    "ProvisioningLogs",
    "MicrosoftGraphActivityLogs",
    "RiskyUsers",
    "UserRiskEvents",
    "RiskyServicePrincipals",
    "ServicePrincipalRiskEvents",
  ]

  entra_id_log_destinations = merge(
    { operations = {
      name         = local.resources.subscription_settings.activity_log_setting_name
      workspace_id = azapi_resource.workspace.id
    } },
    local.sentinel ? { sentinel = {
      name         = local.resources.subscription_settings.sentinel_setting_name
      workspace_id = azapi_resource.sentinel_workspace[0].id
    } } : {},
  )
}

resource "azapi_resource" "entra_id_logs" {
  for_each = local.entra_id_log_destinations

  type      = "microsoft.aadiam/diagnosticSettings@2017-04-01"
  parent_id = "/"
  name      = each.value.name

  body = {
    properties = {
      workspaceId = each.value.workspace_id
      logs = [
        for category in local.entra_id_log_categories :
        { category = category, enabled = contains(local.logging.entra_id_logs, category) }
      ]
    }
  }

  # 並びは Azure が決める。種類の名前で比べ、Azure が後から足した種類は見ない。
  list_unique_id_property    = { "properties.logs" = "category" }
  ignore_other_items_in_list = ["properties.logs"]

  # 消したばかりの設定が、同じ送り先を使っている、と断られることがある（Data sink ... is already used）。
  retry = {
    error_message_regex = concat(module.config.retry.transport, ["AuthorizationFailed", "Data sink"])
  }

  timeouts {
    create = "15m"
    update = "15m"
  }

  depends_on = [azapi_resource.sentinel]
}
