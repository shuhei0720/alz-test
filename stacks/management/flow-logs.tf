# VNet フローログの書き込み先（ADR-0041）。リージョンごとに 1 つ、運用ログのリソースグループに置く。
#
# フローログは、VNet と同じリージョンのストレージにしか書けない。フローログそのものは、
# ハブは接続のスタック、スポークは払い出しのスタックが作る。
#
# ストレージのガードレール（Enforce-GR-Storage0）を、ファイアウォールの例外のほかは、すべて満たす。
# - 公開アクセスは無効。Network Watcher は「信頼済みの Azure サービス」の例外で書く
#   （公開アクセスを無効にしても、この例外は効く）。例外を拒否するポリシー 1 本だけは、
#   ポリシーのスタックが、このリソースグループで適用除外にしている（modules/policy/log-storage-exemption.tf）
# - 共有キーは禁止。Network Watcher は、キーで書けなければ、トークンで書く
# - 記録は 90 日で消す（ライフサイクル管理のルール 1 本。フローログごとの保持の設定は使わない）

locals {
  flow_log_retention_days = 90
  # フローログを書くコンテナー（Network Watcher が作る）
  flow_log_container = "insights-logs-flowlogflowevent"
}

resource "azapi_resource" "flow_log_storage" {
  for_each = local.resources.network_regions

  type      = "Microsoft.Storage/storageAccounts@2026-09-01"
  parent_id = azapi_resource.logs_group.id
  name      = each.value.flow_log_storage_account_name
  location  = each.key
  tags      = local.tags

  body = {
    kind = "StorageV2"
    sku  = { name = "Standard_LRS" }
    properties = {
      accessTier                   = "Hot"
      minimumTlsVersion            = "TLS1_2"
      supportsHttpsTrafficOnly     = true
      allowBlobPublicAccess        = false
      allowSharedKeyAccess         = false
      defaultToOAuthAuthentication = true
      allowCrossTenantReplication  = false
      allowedCopyScope             = "AAD"
      publicNetworkAccess          = "Disabled"
      isSftpEnabled                = false
      isLocalUserEnabled           = false
      # キーは使わない（共有キーは禁止）が、ガードレールがキーの期限を求める。
      keyPolicy = { keyExpirationPeriodInDays = 90 }
      # リソースごとの例外（resourceAccessRules）は書かない。Defender for Cloud の「機密データの検出」が、
      # 自分のスキャナーの例外を足す。空と書くと、適用のたびに、その例外を消してしまう（ADR-0016）。
      # 足されてよい相手は、実環境の検査（tests/spec/storage_checks.py）が確かめる。
      networkAcls = {
        defaultAction       = "Deny"
        bypass              = "AzureServices"
        ipRules             = []
        virtualNetworkRules = []
      }
      encryption = {
        keySource                       = "Microsoft.Storage"
        requireInfrastructureEncryption = true
        services = {
          for service in ["blob", "file", "queue", "table"] : service => { enabled = true, keyType = "Account" }
        }
      }
    }
  }

  response_export_values = []
  retry                  = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready) }

  depends_on = [azapi_resource_action.provider]
}

# Blob の設定は、ストレージと一緒に Azure が作るので、値だけを変える。
# ガードレールが、消したコンテナーを 7 日以上残すことを求める。
resource "azapi_update_resource" "flow_log_blob_service" {
  for_each = azapi_resource.flow_log_storage

  type      = "Microsoft.Storage/storageAccounts/blobServices@2026-09-01"
  parent_id = each.value.id
  name      = "default"

  body = {
    properties = {
      containerDeleteRetentionPolicy = { enabled = true, days = 7 }
    }
  }

  response_export_values = []
}

resource "azapi_resource" "flow_log_lifecycle" {
  for_each = azapi_resource.flow_log_storage

  type      = "Microsoft.Storage/storageAccounts/managementPolicies@2026-09-01"
  parent_id = each.value.id
  name      = "default"

  body = {
    properties = {
      policy = {
        rules = [{
          name    = "flow-logs-retention"
          enabled = true
          type    = "Lifecycle"
          definition = {
            filters = {
              blobTypes   = ["blockBlob"]
              prefixMatch = ["${local.flow_log_container}/"]
            }
            actions = {
              baseBlob = {
                delete = { daysAfterModificationGreaterThan = local.flow_log_retention_days }
              }
            }
          }
        }]
      }
    }
  }

  response_export_values = []
}
