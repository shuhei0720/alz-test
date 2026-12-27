# Microsoft Foundry。モデルと、エージェントを動かす場所。
#
# - エージェントは、利用者の VNet のサブネット（snet-agents）の中で動く。サブネットは、作るときにだけ決められる
# - データの置き場所（capabilitySettings）も、プロジェクトを作るときに決まる。先にここで決めておく
# - 作る人（パイプラインの ID）には、ストレージと Cosmos DB のロールが要る（deployer）

resource "azapi_resource" "deployer" {
  for_each = {
    storage = { id = azapi_resource.storage.id, role = "storage_blob_data_contributor" }
    cosmos  = { id = azapi_resource.cosmos.id, role = "cosmos_db_operator" }
  }

  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = each.value.id
  name      = uuidv5(local.assignment_namespace, "${each.value.id}/deployer")

  body = {
    properties = {
      roleDefinitionId = "${local.role_definition_prefix}/${local.role_ids[each.value.role]}"
      principalId      = var.deployer.object_id
      principalType    = var.deployer.type
    }
  }

  retry = { error_message_regex = var.retry_errors }
}

# 消した Foundry は、48 日の間、削除済みとして残り、エージェントのサブネットをつかんだままになる。
# 完全に消さないと、サブネットも VNet も消せない。作った順の逆に消えるので、本体を消した後に動く。
resource "azapi_resource_action" "purge" {
  type        = "Microsoft.CognitiveServices/locations/resourceGroups/deletedAccounts@2026-11-01"
  resource_id = "${var.subscription}/providers/Microsoft.CognitiveServices/locations/${var.location}/resourceGroups/${basename(var.resource_group_id)}/deletedAccounts/${local.names.foundry}"
  method      = "DELETE"
  when        = "destroy"

  retry = { error_message_regex = concat(var.retry_errors, local.retry_foundry) }

  # エージェントを使った後の完全削除は、サブネットを放すまで終わらず、15 分を超える（実環境で確認）。
  timeouts {
    delete = "90m"
  }
}

resource "azapi_resource" "foundry" {
  type      = "Microsoft.CognitiveServices/accounts@2026-11-01"
  parent_id = var.resource_group_id
  name      = local.names.foundry
  location  = var.location
  tags      = var.tags

  identity {
    type         = "SystemAssigned, UserAssigned"
    identity_ids = [azapi_resource.encryption_identity.id]
  }

  body = {
    kind = "AIServices"
    sku  = { name = "S0" }
    properties = {
      customSubDomainName    = local.names.foundry
      allowProjectManagement = true
      disableLocalAuth       = true
      publicNetworkAccess    = "Disabled"
      networkAcls            = { defaultAction = "Deny", bypass = "None", ipRules = [], virtualNetworkRules = [] }
      # 外へ出る通信は、名前を書いたところだけに絞る（ガードレール）。自分の鍵とデータの置き場所も、書かないと届かない。
      # エージェントが使う外のツール（MCP サーバーなど）は、定義の tool_hosts に書いたものだけ。
      restrictOutboundNetworkAccess = true
      allowedFqdnList = concat([
        "${local.names.key_vault}.vault.azure.net",
        "${local.names.storage}.blob.core.windows.net",
        "${local.names.cosmos}.documents.azure.com",
        "${local.names.search}.search.windows.net",
      ], var.tool_hosts)
      networkInjections = [{ scenario = "agent", subnetArmId = var.subnet_ids.agents, useMicrosoftManagedNetwork = false }]
      capabilitySettings = {
        blobStore     = azapi_resource.storage.id
        documentStore = azapi_resource.cosmos.id
        vectorStore   = azapi_resource.search.id
      }
      encryption = {
        keySource = "Microsoft.KeyVault"
        keyVaultProperties = {
          keyVaultUri = trimsuffix(azapi_resource.key_vault.output.properties.vaultUri, "/")
          keyName     = azapi_resource.key.name
          # Foundry だけは、版を書かないと受け付けない（KeyVaultPropertiesInvalid）。Key Vault が鍵を新しくすると、
          # 次の実行（毎日の定期実行）が、新しい版を渡す。古い版は、その後も 120 日使える（key-vault.tf）。
          keyVersion       = basename(azapi_resource.key.output.properties.keyUriWithVersion)
          identityClientId = azapi_resource.encryption_identity.output.properties.clientId
        }
      }
    }
  }

  # データの置き場所（capabilitySettings）は、azapi が持つ定義にまだない。
  schema_validation_enabled = false
  response_export_values    = ["identity.principalId", "properties.endpoint"]
  retry                     = { error_message_regex = concat(var.retry_errors, local.retry_key) }

  timeouts {
    create = "60m"
    delete = "60m"
  }

  depends_on = [azapi_resource.encryption_role, azapi_resource.deployer, azapi_resource_action.purge, module.data_endpoint]
}

# モデル。使った分だけの課金で、置いておくだけなら費用はかからない。
resource "azapi_resource" "model" {
  for_each = var.models

  type      = "Microsoft.CognitiveServices/accounts/deployments@2026-11-01"
  parent_id = azapi_resource.foundry.id
  name      = each.key

  body = {
    sku = { name = each.value.sku, capacity = each.value.capacity }
    properties = {
      # 版は書かない。Azure の既定の版になり、既定が変わると、自動で上がる。
      model                = { format = "OpenAI", name = each.key }
      versionUpgradeOption = "OnceNewDefaultVersionAvailable"
      raiPolicyName        = "Microsoft.DefaultV2"
    }
  }

  response_export_values = []
  # 同じリソースの配置は、1 つずつしか変えられない。
  locks = [azapi_resource.foundry.id]
  retry = { error_message_regex = concat(var.retry_errors, local.retry_foundry) }
}
