# --- エージェントのプロジェクト（docs/adr/ADR-0036） ------------------------------
#
# 構成の相談と問い合わせのエージェントが、このサブスクリプションを読むためのプロジェクト。
# エージェントの置き場所（Foundry のリソース、種まきが作る）の中に、払い出しごとに 1 つ作る。
# プロジェクトのマネージド ID に、このサブスクリプションの閲覧者だけを付ける。エージェントは、この ID で
# ARM MCP サーバーから Azure を読むので、読めるのは、このサブスクリプションの中だけになる。
# 鍵は持たない。廃止した払い出しでは消す（利用者が相談に使わない）。

locals {
  agent_project      = local.defined && !try(local.definition.decommissioned, false)
  agent_project_name = "${module.config.portal.agent_project_prefix}${var.name}"
  arm_mcp            = module.config.arm_mcp
}

resource "azapi_resource" "agent_project" {
  count = local.agent_project ? 1 : 0

  type      = "Microsoft.CognitiveServices/accounts/projects@2026-11-01"
  parent_id = module.config.portal.foundry_id
  name      = local.agent_project_name
  location  = module.config.control_plane.location
  tags      = local.tags

  identity {
    type = "SystemAssigned"
  }

  body = {
    properties = {
      displayName = local.agent_project_name
      description = "払い出し ${var.name} の相談と問い合わせ。このサブスクリプションだけを読める。"
    }
  }

  response_export_values = ["identity.principalId"]

  # 同じ Foundry のリソースの中の変更は、1 つずつしか通らない（ほかの払い出しと同時だと、断られる）。
  retry = { error_message_regex = concat(module.config.retry.transport, ["RequestConflict", "AnotherOperationInProgress"]) }
}

# ARM MCP サーバーへの接続。プロジェクトのマネージド ID で認証する。
resource "azapi_resource" "arm_mcp" {
  count = local.agent_project ? 1 : 0

  type      = "Microsoft.CognitiveServices/accounts/projects/connections@2026-11-01"
  parent_id = azapi_resource.agent_project[0].id
  name      = local.arm_mcp.connection

  body = {
    properties = {
      category = "RemoteTool"
      target   = local.arm_mcp.url
      authType = "ProjectManagedIdentity"
      audience = local.arm_mcp.audience
      metadata = { type = "generic_mcp", audience = local.arm_mcp.audience }
    }
  }

  # azapi が持つ定義には、プロジェクトのマネージド ID の認証（ProjectManagedIdentity）がまだない。
  # Azure は受け付け、この接続で ARM MCP サーバーを使えることを、実環境で確かめた。
  schema_validation_enabled = false
}

# このサブスクリプションの閲覧者。所有者として割り当てる（vending の ID は、払い出したサブスクリプションの所有者）。
resource "azapi_resource" "agent_reader" {
  count = local.agent_project ? 1 : 0

  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = local.subscription
  name      = uuidv5(local.assignment_namespace, "${var.name}/agent-project/reader")

  body = {
    properties = {
      roleDefinitionId = "${local.subscription}/providers/Microsoft.Authorization/roleDefinitions/${local.role_ids.reader}"
      principalId      = azapi_resource.agent_project[0].output.identity.principalId
      principalType    = "ServicePrincipal"
    }
  }

  # プロジェクトを作り直すと、ID も替わる。
  replace_triggers_refs = ["properties.principalId"]

  # 作ったばかりの ID は、Entra ID に反映されるまで少しかかる。
  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready, ["PrincipalNotFound"]) }
}
