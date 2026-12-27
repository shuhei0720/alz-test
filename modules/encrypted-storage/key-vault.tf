# 鍵つきの、閉じたストレージ。AI の一式（modules/ai-service）と、Databricks の一式（modules/databricks-service）が使う。
#
# - 保存データは、この一式だけの Key Vault の鍵で暗号化する。ガードレール（Enforce-Encrypt-CMK0）が、顧客管理の鍵を求める
# - ストレージは、インターネットに公開しない。境界（ネットワーク セキュリティ境界）で囲み、呼ぶ側が決めた相手だけを通す
#
# 鍵:
# - 鍵は、Azure の管理の API で作る。中身を読み書きする入口（データプレーン）は、閉じたままでよい
# - 使うのは、この一式の ID（names.identity）だけ。鍵で暗号化と復号ができるだけで、鍵そのものは読めない
# - 鍵は、期限（1 年）の 120 日前に、Key Vault が自動で新しい版にする。使う側は版を指定しないので、自動で新しい版に移る
# - 消しても 90 日は残る（完全には消せない設定を、ガードレールが求める）

resource "azapi_resource" "encryption_identity" {
  type      = "Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30"
  parent_id = var.resource_group_id
  name      = var.names.identity
  location  = var.location
  tags      = var.tags

  response_export_values = ["properties.principalId", "properties.clientId"]
  retry                  = { error_message_regex = var.retry_errors }
}

resource "azapi_resource" "key_vault" {
  type      = "Microsoft.KeyVault/vaults@2026-02-01"
  parent_id = var.resource_group_id
  name      = var.names.key_vault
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
  for_each = {
    key_vault_crypto_user            = "12338af0-0e69-4776-bea7-57ae8d297424"
    key_vault_crypto_encryption_user = "e147488a-f6f5-4113-8e2d-b22465e65bf6"
  }

  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = azapi_resource.key_vault.id
  name      = uuidv5(var.assignment_namespace, "${azapi_resource.key_vault.id}/${each.key}")

  body = {
    properties = {
      roleDefinitionId = "${var.subscription}/providers/Microsoft.Authorization/roleDefinitions/${each.value}"
      principalId      = azapi_resource.encryption_identity.output.properties.principalId
      principalType    = "ServicePrincipal"
    }
  }

  replace_triggers_refs = ["properties.principalId"]
  retry                 = { error_message_regex = concat(var.retry_errors, ["PrincipalNotFound"]) }
}
