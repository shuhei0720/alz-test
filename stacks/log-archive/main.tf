# 不変ストレージへのログの書き出し先（ADR-0042）。管理用サブスクリプションに置く。
#
# 監査のログなので、基盤を削除しても、このスタックは、ふだんは残す（config/stacks.yaml の destroy）。
# 基盤を作り直しても、同じ書き出し先を使い続ける。「残すものも消す」を選んだ削除では、保持の設定を外してから
# 消す（src/alzkit/leftovers.py）。保持の設定をロックした後は、期間が過ぎるまで、だれにも消せない。
#
# 書き出し先は、プロファイルによらず作る（空のストレージには、費用がかからない）。
# 書き出しのルールは、切り替え項目 log_immutable_export が有効なときだけ、管理のスタックが作る。
#
# ストレージのガードレール（Enforce-GR-Storage0）を、ファイアウォールの例外のほかは、すべて満たす。
# - 公開アクセスは無効。ワークスペースの書き出しは「信頼済みの Azure サービス」の例外で書く。
#   例外を拒否するポリシー 1 本だけは、ポリシーのスタックが、このリソースグループで適用除外にしている
#   （modules/policy/log-storage-exemption.tf）
# - 共有キーは禁止

module "config" {
  source     = "../../modules/config"
  config_dir = "${path.root}/../../config"
}

locals {
  stack_name = "log-archive"
  stack      = one([for stack in module.config.stacks : stack if stack.name == local.stack_name])

  location  = module.config.primary_region
  tags      = module.config.tags
  toggles   = module.config.toggles
  resources = module.config.platform_resources
  archive   = module.config.logging.immutable_export

  subscription_id = "/subscriptions/${module.config.subscriptions.management}"

  # 書き出しが書くコンテナー。名前は am- とテーブル名（コンテナーの名前は小文字だけ）。
  # 書き出しより先に作り、保持の設定を置いておく。
  containers = { for table in keys(module.config.logging.long_term_retention) : table => "am-${lower(table)}" }

  # 保持の設定のロックは、書き出しを有効にし、設定でロックを求めたときだけ行う。ロックは取り消せない。
  lock = local.toggles.log_immutable_export && local.archive.locked

  # 作ったばかりのリソースグループや、登録したばかりのリソースプロバイダーは、
  # 反映されるまで少し時間がかかる。その間のエラーは、待ってやり直す。
  retry_not_ready = module.config.retry.not_ready
}

# --- リソースプロバイダー -------------------------------------------------------
#
# 登録するのは config/stacks.yaml の resource_providers にあるものだけ（plan の検査が確かめる）。
# 登録は取り消さない。

resource "azapi_resource_action" "provider" {
  for_each = toset(local.stack.resource_providers)

  type        = "Microsoft.Resources/subscriptions@2021-04-01"
  resource_id = local.subscription_id
  action      = "providers/${each.key}/register"
  method      = "POST"
}

# --- 書き出し先 -----------------------------------------------------------------

resource "azapi_resource" "archive_group" {
  type      = "Microsoft.Resources/resourceGroups@2025-04-01"
  parent_id = local.subscription_id
  name      = local.resources.log_archive_resource_group_name
  location  = local.location
  tags      = local.tags

  body = {}

  response_export_values = []
}

resource "azapi_resource" "archive_storage" {
  type      = "Microsoft.Storage/storageAccounts@2026-09-01"
  parent_id = azapi_resource.archive_group.id
  name      = local.resources.log_archive_storage_account_name
  location  = local.location
  tags      = local.tags

  body = {
    kind = "StorageV2"
    # 監査の証跡を、リージョンの障害で失わないよう、ペアのリージョンへ複製する。書き出す量は少ない。
    sku = { name = "Standard_GRS" }
    properties = {
      # 書き出しは追加 BLOB で書く。追加 BLOB には、アクセス層を設定できない。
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
# ガードレールが、消したコンテナーを 7 日以上残すことを求める。消した BLOB も 7 日残す
# （保持の期間の過ぎた BLOB を、ライフサイクル管理が消した後）。
resource "azapi_update_resource" "archive_blob_service" {
  type      = "Microsoft.Storage/storageAccounts/blobServices@2026-09-01"
  parent_id = azapi_resource.archive_storage.id
  name      = "default"

  body = {
    properties = {
      containerDeleteRetentionPolicy = { enabled = true, days = 7 }
      deleteRetentionPolicy          = { enabled = true, days = 7 }
    }
  }

  response_export_values = []
}

resource "azapi_resource" "archive_container" {
  for_each = local.containers

  type      = "Microsoft.Storage/storageAccounts/blobServices/containers@2026-09-01"
  parent_id = "${azapi_resource.archive_storage.id}/blobServices/default"
  name      = each.value

  body = {
    properties = { publicAccess = "None" }
  }

  response_export_values = []

  depends_on = [azapi_update_resource.archive_blob_service]
}

# 保持の設定（時間ベースの保持）。期間が過ぎるまで、BLOB の上書きと削除を拒否する。
# 書き出しは追加 BLOB に書き足すので、書き足しだけは許す。
#
# コンテナーを作ると、Azure は、設定のない状態（状態 Deleted、期間 0 日）を返す。作るのではなく、
# その上に書く（azapi_update_resource）。Terraform から消しても、Azure の設定は残る。
#
# 期間は、最初に設定した後は変えない（ignore_changes）。ロックした後は、延ばすことしかできず、
# 延ばせる回数にも限りがあるので、運用の手順で人が延ばす（docs/operations/OPS-003-operations.md）。
# 実環境テストが、設定ファイルと実際の期間が同じことを確かめる。
resource "azapi_update_resource" "archive_retention" {
  for_each = azapi_resource.archive_container

  type      = "Microsoft.Storage/storageAccounts/blobServices/containers/immutabilityPolicies@2026-09-01"
  parent_id = each.value.id
  name      = "default"

  body = {
    properties = {
      immutabilityPeriodSinceCreationInDays = local.archive.retention_days
      allowProtectedAppendWrites            = true
    }
  }

  response_export_values = ["etag", "properties.state"]

  lifecycle {
    ignore_changes = [body]
  }
}

# ロック。取り消せない。ロックしたものは、書き出しを無効にしてもロックのまま。
#
# 書き出しを無効にした後に、また有効にすると、この操作がもう一度作られる。そのときは、
# ロック済みなので、読むだけにする（ロック済みの設定は、もう一度ロックできない）。
resource "azapi_resource_action" "archive_lock" {
  for_each = { for table, policy in azapi_update_resource.archive_retention : table => policy if local.lock }

  type        = "Microsoft.Storage/storageAccounts/blobServices/containers/immutabilityPolicies@2026-09-01"
  resource_id = each.value.id
  action      = each.value.output.properties.state == "Locked" ? "" : "lock"
  method      = each.value.output.properties.state == "Locked" ? "GET" : "POST"
  # ロックには、いまの設定の ETag が要る。
  headers = { "If-Match" = each.value.output.etag }

  response_export_values = []

  # ロックの後は、ETag と状態が変わる。それで、もう一度実行しない。
  lifecycle {
    ignore_changes = [action, method, headers]
  }
}

# 保持の期間の過ぎた BLOB を消す。期間の過ぎていない BLOB は、保持の設定が削除を拒否する。
resource "azapi_resource" "archive_lifecycle" {
  type      = "Microsoft.Storage/storageAccounts/managementPolicies@2026-09-01"
  parent_id = azapi_resource.archive_storage.id
  name      = "default"

  body = {
    properties = {
      policy = {
        rules = [{
          name    = "archive-retention"
          enabled = true
          type    = "Lifecycle"
          definition = {
            filters = {
              blobTypes   = ["appendBlob"]
              prefixMatch = [for container in values(local.containers) : "${container}/"]
            }
            actions = {
              baseBlob = {
                delete = { daysAfterModificationGreaterThan = local.archive.retention_days }
              }
            }
          }
        }]
      }
    }
  }

  response_export_values = []
}
