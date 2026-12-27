# エージェントのデータを置く 3 つのサービス。Foundry のプロジェクトがある間は、消せない
# （消すと、会話・ファイル・検索が使えなくなり、元に戻せない）。

# ファイル（エージェントに渡したファイルと、作ったファイル）と、暗号化の鍵。
# 鍵は、この一式のほかの部品も使う。
module "files" {
  source = "../encrypted-storage"

  subscription         = var.subscription
  resource_group_id    = var.resource_group_id
  tenant_id            = var.tenant_id
  location             = var.location
  tags                 = var.tags
  assignment_namespace = local.assignment_namespace
  retry_errors         = var.retry_errors
  retry_key            = local.retry_key

  names = {
    identity  = "id-${var.name}-ai-encryption"
    key_vault = local.names.key_vault
    storage   = local.names.storage
    perimeter = "nsp-${var.name}-ai"
  }

  # エージェントに渡すファイルは、Foundry のサービス側（ネットワークの外）が、プロジェクトの ID でストレージに書く。
  inbound = { "from-foundry" = { subscriptions = [{ id = var.subscription }] } }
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
    identity_ids = [module.files.identity.id]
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
      defaultIdentity                    = "UserAssignedIdentity=${module.files.identity.id}"
      keyVaultKeyUri                     = module.files.key.output.properties.keyUri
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
    identity_ids = [module.files.identity.id]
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
          keyVaultUri     = module.files.key_vault.output.properties.vaultUri
          keyVaultKeyName = module.files.key.name
          identity = {
            "@odata.type"        = "#Microsoft.Azure.Search.DataUserAssignedIdentity"
            userAssignedIdentity = module.files.identity.id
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
}
