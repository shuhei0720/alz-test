# エージェントのデータを置く 3 つのサービス。Foundry のプロジェクトがある間は、消せない
# （消すと、会話・ファイル・検索が使えなくなり、元に戻せない）。

# ファイル（エージェントに渡したファイルと、作ったファイル）。
resource "azapi_resource" "storage" {
  type      = "Microsoft.Storage/storageAccounts@2026-09-01"
  parent_id = var.resource_group_id
  name      = local.names.storage
  location  = var.location
  tags      = var.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azapi_resource.encryption_identity.id]
  }

  body = {
    kind = "StorageV2"
    sku  = { name = "Standard_ZRS" }
    properties = {
      accessTier                   = "Hot"
      minimumTlsVersion            = "TLS1_2"
      supportsHttpsTrafficOnly     = true
      allowBlobPublicAccess        = false
      allowSharedKeyAccess         = false
      defaultToOAuthAuthentication = true
      allowCrossTenantReplication  = false
      allowedCopyScope             = "AAD"
      # Foundry の通信だけは、ストレージを囲む境界（perimeter.tf）が通す。
      # SecuredByPerimeter と書いても、ガードレールが Disabled に書き換える（実環境で確認）。
      publicNetworkAccess = "Disabled"
      isSftpEnabled       = false
      isLocalUserEnabled  = false
      # キーは使わない（共有キーは禁止）が、ガードレールがキーの期限を求める。
      keyPolicy = { keyExpirationPeriodInDays = 90 }
      # リソースごとの例外（resourceAccessRules）は書かない。Defender for Cloud が足す（ADR-0016）。
      networkAcls = { defaultAction = "Deny", bypass = "None", ipRules = [], virtualNetworkRules = [] }
      encryption = {
        identity                        = { userAssignedIdentity = azapi_resource.encryption_identity.id }
        keySource                       = "Microsoft.Keyvault"
        keyvaultproperties              = { keyname = azapi_resource.key.name, keyvaulturi = trimsuffix(azapi_resource.key_vault.output.properties.vaultUri, "/") }
        requireInfrastructureEncryption = true
        services = {
          for service in ["blob", "file", "queue", "table"] : service => { enabled = true, keyType = "Account" }
        }
      }
    }
  }

  response_export_values = []
  # 鍵を使うロールが効くまで、数分かかる。
  retry = { error_message_regex = concat(var.retry_errors, local.retry_key) }

  depends_on = [azapi_resource.encryption_role]
}

# 消したものを、7 日間は戻せるようにする。Azure がストレージと一緒に作るもの（default）を、書き換える。
resource "azapi_update_resource" "blob_service" {
  type      = "Microsoft.Storage/storageAccounts/blobServices@2026-09-01"
  parent_id = azapi_resource.storage.id
  name      = "default"

  body = {
    properties = {
      deleteRetentionPolicy          = { enabled = true, days = 7 }
      containerDeleteRetentionPolicy = { enabled = true, days = 7 }
      cors                           = { corsRules = [] }
    }
  }

  response_export_values = []
  retry                  = { error_message_regex = var.retry_errors }
}

# 会話の記録と、エージェントの定義。使った分だけの課金（サーバーレス）。30 日前までの、どの時点にも戻せる。
resource "azapi_resource" "cosmos" {
  type      = "Microsoft.DocumentDB/databaseAccounts@2026-07-15"
  parent_id = var.resource_group_id
  name      = local.names.cosmos
  location  = var.location
  tags      = var.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azapi_resource.encryption_identity.id]
  }

  body = {
    kind = "GlobalDocumentDB"
    properties = {
      databaseAccountOfferType           = "Standard"
      consistencyPolicy                  = { defaultConsistencyLevel = "Session" }
      locations                          = [{ locationName = var.location, failoverPriority = 0, isZoneRedundant = false }]
      capacityMode                       = "Serverless"
      disableLocalAuth                   = true
      disableKeyBasedMetadataWriteAccess = true
      minimalTlsVersion                  = "Tls12"
      publicNetworkAccess                = "Disabled"
      networkAclBypass                   = "None"
      defaultIdentity                    = "UserAssignedIdentity=${azapi_resource.encryption_identity.id}"
      keyVaultKeyUri                     = azapi_resource.key.output.properties.keyUri
      backupPolicy                       = { type = "Continuous", continuousModeProperties = { tier = "Continuous30Days" } }
    }
  }

  # 消すのに 12 分かかった（実環境で確認）。
  timeouts {
    create = "60m"
    delete = "60m"
  }

  # リージョンの名前は、Azure が表示名（Japan East）にして返す。
  lifecycle {
    ignore_changes = [body.properties.locations]
  }

  # 課金の方式（capacityMode）は、azapi が持つ定義にまだない。
  schema_validation_enabled = false
  response_export_values    = []
  retry                     = { error_message_regex = concat(var.retry_errors, local.retry_key) }

  depends_on = [azapi_resource.encryption_role]
}

# 検索（ファイルの中身を探すための索引）。2 台で動かし、1 台が止まっても使える。
# 鍵は、サービス全体の既定にする。エージェントが作る索引も、この鍵で暗号化される。
resource "azapi_resource" "search" {
  type      = "Microsoft.Search/searchServices@2026-09-01-Preview"
  parent_id = var.resource_group_id
  name      = local.names.search
  location  = var.location
  tags      = var.tags

  identity {
    type         = "SystemAssigned, UserAssigned"
    identity_ids = [azapi_resource.encryption_identity.id]
  }

  body = {
    sku = { name = "basic" }
    properties = {
      replicaCount        = 2
      partitionCount      = 1
      hostingMode         = "default"
      semanticSearch      = "free"
      disableLocalAuth    = true
      publicNetworkAccess = "Disabled"
      networkRuleSet      = { bypass = "None", ipRules = [] }
      encryptionWithCmk = {
        enforcement = "Enabled"
        serviceLevelEncryptionKey = {
          keyVaultUri     = azapi_resource.key_vault.output.properties.vaultUri
          keyVaultKeyName = azapi_resource.key.name
          identity = {
            "@odata.type"        = "#Microsoft.Azure.Search.DataUserAssignedIdentity"
            userAssignedIdentity = azapi_resource.encryption_identity.id
          }
        }
      }
    }
  }

  # 作るのに 17 分かかった（実環境で確認）。
  timeouts {
    create = "90m"
    delete = "60m"
  }

  # サービス全体の鍵は、azapi が持つ定義にまだない（プレビュー）。
  schema_validation_enabled = false
  response_export_values    = ["identity.principalId"]
  retry                     = { error_message_regex = concat(var.retry_errors, local.retry_key) }

  depends_on = [azapi_resource.encryption_role]
}
