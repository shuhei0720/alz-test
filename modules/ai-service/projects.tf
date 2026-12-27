# チームごとの場所（Foundry のプロジェクト）。会話・ファイル・エージェントは、プロジェクトの中だけで見える。
#
# - 使う人（チームのグループ）には、自分のプロジェクトの Foundry User と、Foundry 本体の閲覧だけを渡す
# - プロジェクトの ID（エージェントの実行に使う）には、データの置き場所を使うロールを渡す。検索・会話・ファイルとも、
#   サービスの全体にしか渡せない（受け入れること。ADR-0053）
# - 月の費用が上限に達したら、そのプロジェクトのモデルの呼び出しを止める（翌月に戻る）。アプリの呼び出しも、
#   APIM がチームのプロジェクトへ送る（gateway.tf）ので、エージェントと同じ上限で数える

locals {
  # Cosmos DB の中のロール「Cosmos DB Built-in Data Contributor」。
  cosmos_data_contributor = "00000000-0000-0000-0000-000000000002"

  # プロジェクトの ID に渡すロール。
  project_roles = merge([
    for name in keys(var.projects) : {
      "${name}/cosmos"      = { project = name, scope = azapi_resource.cosmos.id, role = "cosmos_db_operator" }
      "${name}/storage"     = { project = name, scope = azapi_resource.storage.id, role = "storage_account_contributor" }
      "${name}/search-data" = { project = name, scope = azapi_resource.search.id, role = "search_index_data_contributor" }
      "${name}/search"      = { project = name, scope = azapi_resource.search.id, role = "search_service_contributor" }
      # ファイルの入れ物は、Foundry が、ファイルごとに、前もって分からない名前で作る。だから、ストレージの全体に渡す。
      "${name}/blobs" = { project = name, scope = azapi_resource.storage.id, role = "storage_blob_data_owner" }
    }
  ]...)

  # 使う人に渡すロール。
  member_roles = merge([
    for name, project in var.projects : {
      "${name}/project" = { principal = project.group_id, scope = azapi_resource.project[name].id, role = "foundry_user" }
      "${name}/account" = { principal = project.group_id, scope = azapi_resource.foundry.id, role = "reader" }
    }
  ]...)
}

resource "azapi_resource" "project" {
  for_each = var.projects

  type      = "Microsoft.CognitiveServices/accounts/projects@2026-11-01"
  parent_id = azapi_resource.foundry.id
  name      = each.key
  location  = var.location
  tags      = var.tags

  identity {
    type = "SystemAssigned"
  }

  body = {
    properties = {
      displayName = each.value.display_name
      description = "${each.value.display_name} の AI の場所"
    }
  }

  response_export_values = ["identity.principalId"]
  # 同じリソースのプロジェクトは、1 つずつしか作れない。
  locks = [azapi_resource.foundry.id]
  retry = { error_message_regex = concat(var.retry_errors, local.retry_foundry) }

  timeouts {
    create = "60m"
  }

  # データの置き場所と、閉域の入口がそろってから作る。
  depends_on = [module.foundry_endpoint, azapi_update_resource.blob_service, azapi_resource.model]
}

resource "azapi_resource" "project_role" {
  for_each = local.project_roles

  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = each.value.scope
  name      = uuidv5(local.assignment_namespace, "${azapi_resource.project[each.value.project].id}/${each.key}")

  body = {
    properties = {
      roleDefinitionId = "${local.role_definition_prefix}/${local.role_ids[each.value.role]}"
      principalId      = azapi_resource.project[each.value.project].output.identity.principalId
      principalType    = "ServicePrincipal"
    }
  }

  replace_triggers_refs = ["properties.principalId"]
  retry                 = { error_message_regex = concat(var.retry_errors, local.retry_principal) }
}

# 会話の読み書き（Cosmos DB のデータのロール）。データベース（enterprise_memory）は、この後に Foundry が作る。
# まだないものは範囲に書けないので、範囲は Cosmos DB 全体。この Cosmos DB は Foundry だけが使い、
# データベースも 1 つなので、届く範囲は同じ。
resource "azapi_resource" "project_data" {
  for_each = var.projects

  type      = "Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2026-07-15"
  parent_id = azapi_resource.cosmos.id
  name      = uuidv5(local.assignment_namespace, "${azapi_resource.project[each.key].id}/data")

  body = {
    properties = {
      roleDefinitionId = "${azapi_resource.cosmos.id}/sqlRoleDefinitions/${local.cosmos_data_contributor}"
      principalId      = azapi_resource.project[each.key].output.identity.principalId
      scope            = azapi_resource.cosmos.id
    }
  }

  locks = [azapi_resource.cosmos.id]
  retry = { error_message_regex = concat(var.retry_errors, local.retry_principal) }
}

# プロジェクトのデータの置き場所。本体の capabilitySettings だけでは、入れ物（Cosmos DB のデータベースと、ストレージの
# コンテナー）が作られず、エージェントの作成もファイルの追加も断られる（2026-12-27、実環境で確認）。
# これを作ると、Foundry がプロジェクトの ID で入れ物を作る。つなぎ先の名前は、capabilitySettings から Foundry が付けたもの。
resource "azapi_resource" "project_storage" {
  for_each = var.projects

  type      = "Microsoft.CognitiveServices/accounts/projects/capabilityHosts@2026-11-01"
  parent_id = azapi_resource.project[each.key].id
  name      = "agents"

  body = {
    properties = {
      threadStorageConnections = ["capabilitySettingsDocumentStore"]
      vectorStoreConnections   = ["capabilitySettingsVectorStore"]
      storageConnections       = ["capabilitySettingsBlobStore"]
    }
  }

  response_export_values = []
  locks                  = [azapi_resource.foundry.id]
  retry                  = { error_message_regex = concat(var.retry_errors, local.retry_foundry) }

  timeouts {
    create = "60m"
    delete = "60m"
  }

  # 入れ物を作るのは、プロジェクトの ID。権限を渡した後に作る。
  depends_on = [azapi_resource.project_role, azapi_resource.project_data]
}

resource "azapi_resource" "member" {
  for_each = local.member_roles

  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = each.value.scope
  name      = uuidv5(local.assignment_namespace, "${each.value.scope}/${each.value.principal}")

  body = {
    properties = {
      roleDefinitionId = "${local.role_definition_prefix}/${local.role_ids[each.value.role]}"
      principalId      = each.value.principal
      principalType    = "Group"
    }
  }

  replace_triggers_refs = ["properties.principalId"]
  retry                 = { error_message_regex = concat(var.retry_errors, local.retry_principal) }
}

# 月の費用の上限（プレビュー）。80% で記録し、100% で止める。効くまで 15 分ほどかかる。
# プロジェクトではなく、Foundry 本体に置く。プロジェクトに置くと、プロジェクトを消せなくなる。
resource "azapi_resource" "cost_limit" {
  for_each = var.projects

  type      = "Microsoft.CognitiveServices/accounts/costControls@2026-11-15-preview"
  parent_id = azapi_resource.foundry.id
  name      = "monthly-${each.key}"

  body = {
    properties = {
      category   = "Cost"
      amount     = each.value.monthly_limit_usd
      timeGrain  = "Monthly"
      timePeriod = { startDate = formatdate("YYYY-MM-01'T'00:00:00'Z'", terraform_data.created.input), endDate = "2099-12-31T00:00:00Z" }
      filter     = { additionalInfo = { name = "project", operator = "In", values = [each.key] } }
      providerProperties = {
        actions = {
          Block100 = { type = "Block", operator = "GreaterThanOrEqualTo", threshold = 100, thresholdType = "Percentage" }
        }
      }
    }
  }

  schema_validation_enabled = false
  response_export_values    = []
  locks                     = [azapi_resource.foundry.id]
  retry                     = { error_message_regex = concat(var.retry_errors, local.retry_foundry) }

  depends_on = [azapi_resource.project]
}
