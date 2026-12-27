# 保存データを暗号化する鍵。ガードレール（Enforce-Encrypt-CMK0）が、顧客管理の鍵を求める。
#
# - 鍵は、Azure の管理の API で作る。中身を読み書きする入口（データプレーン）は、閉じたままでよい
# - 使うのは、この一式の ID（id-…-ai-encryption）だけ。鍵で暗号化と復号ができるだけで、鍵そのものは読めない
# - 鍵は、期限（1 年）の 120 日前に、Key Vault が自動で新しい版にする。使う側は版を指定しないので、自動で新しい版に移る
# - 消しても 90 日は残る（完全には消せない設定を、ガードレールが求める）

resource "azapi_resource" "encryption_identity" {
  type      = "Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30"
  parent_id = var.resource_group_id
  name      = "id-${var.name}-ai-encryption"
  location  = var.location
  tags      = var.tags

  response_export_values = ["properties.principalId", "properties.clientId"]
  retry                  = { error_message_regex = var.retry_errors }
}

resource "azapi_resource" "key_vault" {
  type      = "Microsoft.KeyVault/vaults@2026-02-01"
  parent_id = var.resource_group_id
  name      = local.names.key_vault
  location  = var.location
  tags      = var.tags

  body = {
    properties = {
      tenantId                  = var.tenant_id
      sku                       = { family = "A", name = "standard" }
      enableRbacAuthorization   = true
      enableSoftDelete          = true
      softDeleteRetentionInDays = 90
      enablePurgeProtection     = true
      publicNetworkAccess       = "Disabled"
      # 暗号化に使うサービス（ストレージ、Cosmos DB など）は、信頼されたサービスとして鍵を使う。
      networkAcls = { bypass = "AzureServices", defaultAction = "Deny", ipRules = [], virtualNetworkRules = [] }
    }
  }

  response_export_values = ["properties.vaultUri"]
  retry                  = { error_message_regex = var.retry_errors }
}

resource "azapi_resource" "key" {
  type      = "Microsoft.KeyVault/vaults/keys@2026-02-01"
  parent_id = azapi_resource.key_vault.id
  name      = "encryption"

  body = {
    properties = {
      kty     = "RSA"
      keySize = 3072
      # Foundry は、データの鍵を包む（wrapKey）ほかに、署名もする。ないと、ファイルの追加が断られる。
      keyOps = ["sign", "verify", "wrapKey", "unwrapKey"]
      rotationPolicy = {
        attributes = { expiryTime = "P1Y" }
        lifetimeActions = [
          { trigger = { timeBeforeExpiry = "P120D" }, action = { type = "rotate" } },
          { trigger = { timeBeforeExpiry = "P30D" }, action = { type = "notify" } },
        ]
      }
    }
  }

  # Azure は、動作の名前を大文字で始めて返す。
  ignore_casing          = true
  response_export_values = ["properties.keyUri", "properties.keyUriWithVersion"]
  retry                  = { error_message_regex = var.retry_errors }

  lifecycle {
    # 版は、Key Vault が替える。
    ignore_changes = [body.properties.attributes]
    # 鍵だけを消すことは、Azure が受け付けない（DeleteNotSupported）。Key Vault を消すと、一緒に消える。
    destroy = false
  }
}

resource "azapi_resource" "encryption_role" {
  for_each = toset(["key_vault_crypto_user", "key_vault_crypto_encryption_user"])

  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = azapi_resource.key_vault.id
  name      = uuidv5(local.assignment_namespace, "${azapi_resource.key_vault.id}/${each.key}")

  body = {
    properties = {
      roleDefinitionId = "${local.role_definition_prefix}/${local.role_ids[each.key]}"
      principalId      = azapi_resource.encryption_identity.output.properties.principalId
      principalType    = "ServicePrincipal"
    }
  }

  replace_triggers_refs = ["properties.principalId"]
  retry                 = { error_message_regex = concat(var.retry_errors, local.retry_principal) }
}
