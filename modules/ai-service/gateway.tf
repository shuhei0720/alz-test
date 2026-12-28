# AI の入口（API Management の AI ゲートウェイ）。アプリがモデルを呼ぶときに通る。
#
# - 使い方は、OpenAI の API のまま（接続先を https://<名前>.azure-api.net/openai/v1 にするだけ）
# - 鍵は配らない。呼ぶのは、チームの定義に書いたアプリのマネージド ID だけ。トークンの中の ID で、どのチームかを決める
# - 呼び出しは、そのチームのプロジェクトへ送る。費用の上限は、エージェントの分と合わせて数える（projects.tf）
# - 1 つのチームが、モデルの枠を使い切らないよう、チームごとに 1 分あたりのトークン数を抑える
#
# Foundry の画面で作るエージェントは、ここを通らない（Foundry の中で、モデルを直接呼ぶ）。上限は同じものが効く。

locals {
  # 1 つのチームが使える、1 分あたりのトークン数。いちばん大きいモデルの枠の半分。
  team_tokens_per_minute = floor(max([for model in var.models : model.capacity]...) * 1000 / 2)

  # アプリに許す操作。モデルの管理（配置など）は、ここからはできない。
  gateway_operations = {
    chat-completions  = { method = "POST", path = "/chat/completions", limited = true }
    responses         = { method = "POST", path = "/responses", limited = true }
    responses-compact = { method = "POST", path = "/responses/compact", limited = true }
    embeddings        = { method = "POST", path = "/embeddings", limited = false }
    models            = { method = "GET", path = "/models", limited = false }
  }

  callers = { for name, project in var.projects : name => project.callers if length(project.callers) > 0 }

  # APIM は、読み出すときに、字下げをタブに、改行を CRLF にして返す。同じ形で送る（要素も 1 行に 1 つ書く）。
  # 違うと、中身が同じでも、いつも差分になる。
  gateway_policies = {
    for name, xml in { api = local.gateway_policy, limit = local.gateway_limit_policy } :
    name => replace(replace(chomp(xml), "  ", "\t"), "\n", "\r\n")
  }

  gateway_teams = join("\n      ", flatten([
    for name, condition in merge(
      { for team, ids in local.callers : team => "new [] { ${join(", ", [for id in ids : "\"${id}\""])} }.Contains((string)context.Variables[\"oid\"])" },
      # 使うチームがなくても、分岐には 1 つ要る。
      { "" = "false" },
    ) : ["<when condition=\"@(${condition})\">", "  <set-variable name=\"team\" value=\"${name}\" />", "</when>"]
  ]))

  gateway_policy = <<-XML
    <policies>
      <inbound>
        <validate-azure-ad-token tenant-id="${var.tenant_id}" output-token-variable-name="caller" failed-validation-httpcode="401">
          <audiences>
            <audience>https://cognitiveservices.azure.com</audience>
            <audience>https://ai.azure.com</audience>
          </audiences>
        </validate-azure-ad-token>
        <set-variable name="oid" value="@(((Jwt)context.Variables["caller"]).Claims.GetValueOrDefault("oid", ""))" />
        <choose>
          ${local.gateway_teams}
          <otherwise>
            <return-response>
              <set-status code="403" reason="Forbidden" />
              <set-header name="Content-Type" exists-action="override">
                <value>application/json</value>
              </set-header>
              <set-body>{"error":{"code":"not_registered","message":"This identity is not registered for the AI service. Add it to the callers of your team. On a VM with several managed identities, name the client ID of the registered one when you get the token."}}</set-body>
            </return-response>
          </otherwise>
        </choose>
        <authentication-managed-identity resource="https://ai.azure.com" />
        <set-backend-service base-url="@("${local.foundry_url}/api/projects/" + (string)context.Variables["team"] + "/openai/v1")" />
      </inbound>
      <backend>
        <forward-request timeout="600" buffer-response="false" />
      </backend>
      <outbound />
      <on-error />
    </policies>
  XML

  # 枠を数える操作だけに足す。
  gateway_limit_policy = <<-XML
    <policies>
      <inbound>
        <base />
        <llm-token-limit counter-key="@((string)context.Variables["team"])" tokens-per-minute="${local.team_tokens_per_minute}" estimate-prompt-tokens="false" remaining-tokens-header-name="x-ratelimit-remaining-tokens" />
      </inbound>
      <backend>
        <base />
      </backend>
      <outbound>
        <base />
      </outbound>
      <on-error>
        <base />
      </on-error>
    </policies>
  XML
}

resource "azapi_resource" "gateway" {
  count = var.gateway == null ? 0 : 1

  type      = "Microsoft.ApiManagement/service@2024-05-01"
  parent_id = var.resource_group_id
  name      = local.names.gateway
  location  = var.location
  tags      = var.tags

  identity {
    type = "SystemAssigned"
  }

  body = {
    sku = { name = "StandardV2", capacity = 1 }
    properties = {
      publisherName        = var.name
      publisherEmail       = var.gateway.contact
      virtualNetworkType   = "External"
      apiVersionConstraint = { minApiVersion = "2024-05-01" }
      virtualNetworkConfiguration = {
        subnetResourceId = var.subnet_ids.gateway
      }
    }
  }

  response_export_values = ["identity.principalId", "properties.gatewayUrl"]
  retry                  = { error_message_regex = concat(var.retry_errors, local.retry_exempted) }

  timeouts {
    create = "90m"
    delete = "60m"
  }

  # インターネット側の入口を閉じるのは、閉域の入口ができた後（下の gateway_closed）。作るときには閉じられない。
  # 本体を書き直すと開いてしまうので、作った後は、下の更新だけが持つ。
  lifecycle {
    ignore_changes = [body]
  }
}

module "gateway_endpoint" {
  source = "../private-endpoint"
  count  = var.gateway == null ? 0 : 1

  name              = "${var.name}-ai-gateway-${var.short_name}"
  resource_group_id = var.resource_group_id
  location          = var.location
  tags              = var.tags
  subnet_id         = var.subnet_ids.endpoints
  target_id         = azapi_resource.gateway[0].id
  group             = "Gateway"
  dns_zone_ids      = [var.dns_zone_ids["privatelink.azure-api.net"]]
  retry_errors      = var.retry_errors
}

resource "azapi_update_resource" "gateway_closed" {
  count = var.gateway == null ? 0 : 1

  type        = "Microsoft.ApiManagement/service@2024-05-01"
  resource_id = azapi_resource.gateway[0].id

  body = {
    properties = {
      publicNetworkAccess = "Disabled"
      publisherEmail      = var.gateway.contact
      # 読み出しに出てこないので、更新のたびに書く。書かないと、ガードレール（Deny-Apim-Version）が更新を断る。
      apiVersionConstraint = { minApiVersion = "2024-05-01" }
    }
  }

  response_export_values = []
  retry                  = { error_message_regex = concat(var.retry_errors, local.retry_gateway, local.retry_exempted) }

  timeouts {
    create = "60m"
    update = "60m"
  }

  depends_on = [module.gateway_endpoint]
}

# APIM から Foundry を呼ぶ権限。エージェントを変えることはできない。
resource "azapi_resource" "gateway_role" {
  count = var.gateway == null ? 0 : 1

  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = azapi_resource.foundry.id
  name      = uuidv5(local.assignment_namespace, "${azapi_resource.gateway[0].id}/foundry")

  body = {
    properties = {
      roleDefinitionId = "${local.role_definition_prefix}/${local.role_ids["foundry_user"]}"
      principalId      = azapi_resource.gateway[0].output.identity.principalId
      principalType    = "ServicePrincipal"
    }
  }

  replace_triggers_refs = ["properties.principalId"]
  retry                 = { error_message_regex = concat(var.retry_errors, local.retry_principal) }
}

resource "azapi_resource" "gateway_api" {
  count = var.gateway == null ? 0 : 1

  type      = "Microsoft.ApiManagement/service/apis@2024-05-01"
  parent_id = azapi_resource.gateway[0].id
  name      = "openai"

  body = {
    properties = {
      displayName          = "AI モデル"
      path                 = "openai/v1"
      protocols            = ["https"]
      serviceUrl           = local.foundry_url
      subscriptionRequired = false
    }
  }

  response_export_values = []
  retry                  = { error_message_regex = concat(var.retry_errors, local.retry_gateway) }

  depends_on = [azapi_update_resource.gateway_closed]
}

resource "azapi_resource" "gateway_operation" {
  for_each = var.gateway == null ? {} : local.gateway_operations

  type      = "Microsoft.ApiManagement/service/apis/operations@2024-05-01"
  parent_id = azapi_resource.gateway_api[0].id
  name      = each.key

  body = {
    properties = {
      displayName        = each.key
      method             = each.value.method
      urlTemplate        = each.value.path
      templateParameters = []
    }
  }

  response_export_values = []
  locks                  = [azapi_resource.gateway_api[0].id]
  retry                  = { error_message_regex = concat(var.retry_errors, local.retry_gateway) }
}

resource "azapi_resource" "gateway_policy" {
  count = var.gateway == null ? 0 : 1

  type      = "Microsoft.ApiManagement/service/apis/policies@2024-05-01"
  parent_id = azapi_resource.gateway_api[0].id
  name      = "policy"

  body = { properties = { format = "rawxml", value = local.gateway_policies.api } }

  # 書いたままの形（引用符など）で読む。
  read_query_parameters  = { format = ["rawxml"] }
  response_export_values = []
  locks                  = [azapi_resource.gateway_api[0].id]
  retry                  = { error_message_regex = concat(var.retry_errors, local.retry_gateway) }
}

resource "azapi_resource" "gateway_limit" {
  for_each = var.gateway == null ? {} : { for name, operation in local.gateway_operations : name => operation if operation.limited }

  type      = "Microsoft.ApiManagement/service/apis/operations/policies@2024-05-01"
  parent_id = azapi_resource.gateway_operation[each.key].id
  name      = "policy"

  body = { properties = { format = "rawxml", value = local.gateway_policies.limit } }

  # 書いたままの形（引用符など）で読む。
  read_query_parameters  = { format = ["rawxml"] }
  response_export_values = []
  locks                  = [azapi_resource.gateway_api[0].id]
  retry                  = { error_message_regex = concat(var.retry_errors, local.retry_gateway) }

  depends_on = [azapi_resource.gateway_policy]
}
