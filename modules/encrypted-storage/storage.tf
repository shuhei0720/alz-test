# --- ストレージ -----------------------------------------------------------------

resource "azapi_resource" "storage" {
  type      = "Microsoft.Storage/storageAccounts@2026-09-01"
  parent_id = var.resource_group_id
  name      = var.names.storage
  location  = var.location
  tags      = var.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [azapi_resource.encryption_identity.id]
  }

  body = {
    kind = "StorageV2"
    sku  = { name = "Standard_ZRS" }
    properties = merge({
      accessTier                   = "Hot"
      minimumTlsVersion            = "TLS1_2"
      supportsHttpsTrafficOnly     = true
      allowBlobPublicAccess        = false
      allowSharedKeyAccess         = false
      defaultToOAuthAuthentication = true
      allowCrossTenantReplication  = false
      allowedCopyScope             = "AAD"
      # 許した相手だけは、ストレージを囲む境界（perimeter.tf）が通す。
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
      # フォルダーを持てる形（Data Lake Storage Gen2）。後から変えられない。
    }, var.hierarchical ? { isHnsEnabled = true } : {})
  }

  response_export_values = []
  # 鍵を使うロールが効くまで、数分かかる。
  retry = { error_message_regex = concat(var.retry_errors, var.retry_key) }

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
