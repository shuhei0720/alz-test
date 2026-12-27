# コンテナーの置き場（Azure Container Registry）。エージェントやアプリのイメージを置く。
#
# - 入口は閉域だけ。GitHub Actions からは、GitHub の置き場（ghcr.io）で作ったイメージを、取り込む（az acr import）。
#   取りに行くのは Container Registry の側なので、閉域の中に、別の実行環境を用意しなくてよい。
#   中で作る機能（az acr build）は、閉じた置き場では動かない（動かすための仕組みが、日本にない）ので、使わない
# - 権限は、チームの名前で始まる場所（<チーム>/…）だけに渡す。ほかのチームのイメージは見えない。
#   取り込みの権限だけは、場所を絞れない（受け入れること。ADR-0053）

resource "azapi_resource" "registry" {
  count = var.registry ? 1 : 0

  type      = "Microsoft.ContainerRegistry/registries@2025-11-01"
  parent_id = var.resource_group_id
  name      = local.names.registry
  location  = var.location
  tags      = var.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azapi_resource.encryption_identity.id]
  }

  body = {
    sku = { name = "Premium" }
    properties = {
      adminUserEnabled                 = false
      anonymousPullEnabled             = false
      dataEndpointEnabled              = true
      publicNetworkAccess              = "Disabled"
      networkRuleBypassOptions         = "AzureServices"
      networkRuleBypassAllowedForTasks = false
      networkRuleSet                   = { defaultAction = "Deny", ipRules = [] }
      roleAssignmentMode               = "AbacRepositoryPermissions"
      encryption = {
        status = "enabled"
        keyVaultProperties = {
          identity      = azapi_resource.encryption_identity.output.properties.clientId
          keyIdentifier = azapi_resource.key.output.properties.keyUri
        }
      }
      policies = {
        azureADAuthenticationAsArmPolicy = { status = "disabled" }
        exportPolicy                     = { status = "disabled" }
      }
    }
  }

  schema_validation_enabled = false
  response_export_values    = ["properties.loginServer"]
  retry                     = { error_message_regex = concat(var.retry_errors, local.retry_key) }

  depends_on = [azapi_resource.encryption_role]
}

module "registry_endpoint" {
  source = "../private-endpoint"
  count  = var.registry ? 1 : 0

  name              = "${var.name}-ai-registry-${var.short_name}"
  resource_group_id = var.resource_group_id
  location          = var.location
  tags              = var.tags
  subnet_id         = var.subnet_ids.endpoints
  target_id         = azapi_resource.registry[0].id
  group             = "registry"
  dns_zone_ids      = [var.dns_zone_ids["privatelink.azurecr.io"]]
  retry_errors      = var.retry_errors
}

locals {
  # チームのグループと、GitHub Actions のアプリ（builders）は、取り込みと、閉域の中からの書き込みができる。
  # プロジェクトの ID（エージェントの実行）は読むだけ。
  registry_writers = merge([
    for name, project in var.projects : merge(
      { "${name}/members" = { project = name, principal = project.group_id, type = "Group" } },
      { for id in project.builders : "${name}/builder/${id}" => { project = name, principal = id, type = "ServicePrincipal" } },
    )
  ]...)
  # 場所で絞る操作。ロールにない操作を条件に書くと、割り当てが断られる（実環境で確認）。
  # 置き場にある名前の一覧（catalog）は、取り込みのロールにだけある。
  registry_scoped = {
    repository_reader = ["Microsoft.ContainerRegistry/registries/repositories/*"]
    repository_writer = ["Microsoft.ContainerRegistry/registries/repositories/*"]
    registry_importer = [
      "Microsoft.ContainerRegistry/registries/repositories/*",
      "Microsoft.ContainerRegistry/registries/catalog/read",
    ]
  }
  registry_roles = var.registry ? merge(
    { for item in flatten([
      for key, writer in local.registry_writers : [
        for role in ["repository_writer", "registry_importer"] : merge(writer, { key = "${key}/${role}", role = role })
      ]
    ]) : item.key => item },
    { for name, project in azapi_resource.project : "${name}/agents/repository_reader" => {
      project = name, principal = project.output.identity.principalId, type = "ServicePrincipal", role = "repository_reader"
    } },
  ) : {}
}

resource "azapi_resource" "registry_role" {
  for_each = local.registry_roles

  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = azapi_resource.registry[0].id
  name      = uuidv5(local.assignment_namespace, "${azapi_resource.registry[0].id}/${each.key}")

  body = {
    properties = merge(
      {
        roleDefinitionId = "${local.role_definition_prefix}/${local.role_ids[each.value.role]}"
        principalId      = each.value.principal
        principalType    = each.value.type
      },
      # イメージの中身と名前は、<チーム>/ で始まる場所だけ。
      {
        conditionVersion = "2.0"
        condition = join(" ", [
          "(${join(" AND ", [for action in local.registry_scoped[each.value.role] : "!(ActionMatches{'${action}'})"])})",
          "OR (@Request[Microsoft.ContainerRegistry/registries/repositories:name]",
          "StringStartsWithIgnoreCase '${each.value.project}/')",
        ])
      },
    )
  }

  replace_triggers_refs = ["properties.principalId"]
  retry                 = { error_message_regex = concat(var.retry_errors, local.retry_principal) }
}
