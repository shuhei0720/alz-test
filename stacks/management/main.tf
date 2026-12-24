# 運用ログの保存先と、基盤管理者への通知。管理用サブスクリプションに置く。
#
# - ログの保存先（Log Analytics ワークスペース）
# - 仮想マシンの監視に使うデータ収集ルールと、Azure Monitor エージェント用の ID
# - AMBA のログ検索のアラートが使う ID（切り替え項目 amba。amba.tf。無効にしたときの片付けは、パイプラインが行う）
# - 基盤用サブスクリプションの予算（通知先は config/settings.yaml の contacts.platform_alerts）
# - 管理用とセキュリティ用のサブスクリプションの、Defender for Cloud の設定（subscription-settings.tf）
#
# 名前と ID は modules/config が命名規則から組み立てる。ポリシーのスタックは、同じ値を
# 割り当てのパラメーターに使う。ポリシーは、このスタックの後に apply される
# （ここで作るリソースを対象に、修復用の ID へロールを割り当てるため）。

module "config" {
  source     = "../../modules/config"
  config_dir = "${path.root}/../../config"
}

locals {
  stack_name = "management"
  stack      = one([for stack in module.config.stacks : stack if stack.name == local.stack_name])

  location  = module.config.primary_region
  tags      = module.config.tags
  toggles   = module.config.toggles
  logging   = module.config.logging
  resources = module.config.platform_resources
  contacts  = module.config.contacts

  subscription_id = "/subscriptions/${module.config.subscriptions.management}"

  # 作ったばかりのリソースグループや、登録したばかりのリソースプロバイダーは、
  # 反映されるまで少し時間がかかる。その間のエラーは、待ってやり直す。
  retry_not_ready = module.config.retry.not_ready
}

# --- リソースプロバイダー -------------------------------------------------------
#
# 登録するのは config/stacks.yaml の resource_providers にあるものだけ（plan の検査が確かめる）。
# 登録は取り消さない。基盤を削除しても、登録は残る。

resource "azapi_resource_action" "provider" {
  for_each = toset(local.stack.resource_providers)

  type        = "Microsoft.Resources/subscriptions@2021-04-01"
  resource_id = local.subscription_id
  action      = "providers/${each.key}/register"
  method      = "POST"
}

# --- ログの保存先 ---------------------------------------------------------------

resource "azapi_resource" "logs_group" {
  type      = "Microsoft.Resources/resourceGroups@2025-04-01"
  parent_id = local.subscription_id
  name      = local.resources.logs_resource_group_name
  location  = local.location
  tags      = local.tags

  body = {}
}

resource "azapi_resource" "workspace" {
  type      = "Microsoft.OperationalInsights/workspaces@2026-03-01"
  parent_id = azapi_resource.logs_group.id
  name      = local.resources.log_analytics_workspace_name
  location  = local.location
  tags      = local.tags

  body = {
    properties = merge(
      {
        sku = { name = "PerGB2018" }
        # 分析用の保持。これを過ぎた分は消える。長期保管するテーブルは下で個別に延ばす。
        retentionInDays = local.logging.retention_days
        # 1 日あたりの取り込み上限は設けない（-1）。上限に達すると、その日の残りのログが失われ、
        # 監査と調査に要るログも欠ける。費用の歯止めは、管理用サブスクリプションの予算の通知。
        workspaceCapping = { dailyQuotaGb = -1 }
        features = {
          # キーでの取り込みと検索を止め、Entra ID の認証だけを通す。
          disableLocalAuth = true
          # 利用者は、自分が読めるリソースのログだけを検索できる（ワークスペース全体の権限は要らない）。
          enableLogAccessUsingOnlyResourcePermissions = true
        }
        # 取り込みと検索は、公開の接続口で受ける。守りは Entra ID の認証と権限。
        # 閉じるには Azure Monitor Private Link Scope と Private Endpoint が要る（固定費がかかる）。
        publicNetworkAccessForIngestion = "Enabled"
        publicNetworkAccessForQuery     = "Enabled"
      },
      # 副リージョンへの複製。取り込み量に応じた費用がかかる。
      local.toggles.log_replication ? {
        replication = {
          enabled  = true
          location = local.secondary_location
        }
      } : {},
    )
  }

  retry = {
    error_message_regex = concat(module.config.retry.transport, local.retry_not_ready)
  }

  depends_on = [azapi_resource_action.provider]
}

locals {
  secondary_locations = [for name, region in module.config.regions : name if region.role == "secondary"]
  secondary_location  = try(local.secondary_locations[0], null)
}

# 長期保管するテーブル。テーブルは Azure が用意しているので、設定だけを変える。
# 削除しても、テーブルの設定は元に戻さない（ワークスペースごと消える）。
resource "azapi_update_resource" "long_term_table" {
  for_each = local.logging.long_term_retention

  type      = "Microsoft.OperationalInsights/workspaces/tables@2026-03-01"
  parent_id = azapi_resource.workspace.id
  name      = each.key

  body = {
    properties = {
      totalRetentionInDays = each.value
    }
  }
}

# --- 仮想マシンの監視 -----------------------------------------------------------

# Azure Monitor エージェントが、ログを送るときに使う ID。ポリシーが仮想マシンに割り当てる。
resource "azapi_resource" "monitor_agent_identity" {
  type      = "Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30"
  parent_id = azapi_resource.logs_group.id
  name      = local.resources.monitor_agent_identity_name
  location  = local.location
  tags      = local.tags

  body = {}

  retry = {
    error_message_regex = concat(module.config.retry.transport, local.retry_not_ready)
  }

  depends_on = [azapi_resource_action.provider]
}

locals {
  # データ収集ルールが書き込むテーブルを、ワークスペースに用意するソリューション。
  # ソリューションそのものに費用はかからない。費用は、取り込んだログの量で決まる。
  solutions = toset(local.toggles.change_tracking ? ["ChangeTracking"] : [])

  workspace_destination = {
    logAnalytics = [{
      name                = "workspace"
      workspaceResourceId = azapi_resource.workspace.id
    }]
  }

  change_tracking_streams = [
    "Microsoft-ConfigurationChange",
    "Microsoft-ConfigurationChangeV2",
    "Microsoft-ConfigurationData",
  ]

  # データ収集ルール。ルールを置くだけでは、何も集まらない。
  # 仮想マシンへの関連付けは、ポリシーが行う（切り替え項目が有効なときだけ割り当てる）。
  data_collection_rules = merge(
    {
      # 性能と、プロセス・通信の依存関係（VM insights）。ALZ の割り当て（Deploy-VM-Monitoring など）は
      # 両方を集める設定なので、ルールも両方を受ける。
      vminsights = {
        description = "仮想マシンの性能と、プロセス・通信の依存関係（VM insights）を集める。"
        dataSources = {
          performanceCounters = [{
            name                       = "VMInsightsPerfCounters"
            streams                    = ["Microsoft-InsightsMetrics"]
            samplingFrequencyInSeconds = 60
            counterSpecifiers          = ["\\VmInsights\\DetailedMetrics"]
          }]
          extensions = [{
            name          = "DependencyAgentDataSource"
            extensionName = "DependencyAgent"
            streams       = ["Microsoft-ServiceMap"]
          }]
        }
        dataFlows = [
          {
            streams      = ["Microsoft-InsightsMetrics"]
            destinations = ["workspace"]
          },
          {
            streams      = ["Microsoft-ServiceMap"]
            destinations = ["workspace"]
          },
        ]
      }
    },
    local.toggles.change_tracking ? {
      changetracking = {
        description = "仮想マシンの変更（ファイル、ソフトウェア、サービス）とインベントリを集める。"
        dataSources = {
          extensions = [
            for os, seconds in { Windows = { files = 2700, software = 1800, services = 1800 }, Linux = { files = 900, software = 300, services = 300 } } : {
              name                       = "ChangeTracking-${os}"
              extensionName              = "ChangeTracking-${os}"
              streams                    = local.change_tracking_streams
              extensionSettings = {
                enableFiles       = true
                enableSoftware    = true
                enableRegistry    = false
                enableServices    = true
                enableInventory   = true
                fileSettings      = { fileCollectionFrequency = seconds.files }
                softwareSettings  = { softwareCollectionFrequency = seconds.software }
                servicesSettings  = { serviceCollectionFrequency = seconds.services }
                inventorySettings = { inventoryCollectionFrequency = 36000 }
              }
            }
          ]
        }
        dataFlows = [{
          streams      = local.change_tracking_streams
          destinations = ["workspace"]
        }]
      }
    } : {},
  )
}

resource "azapi_resource" "solution" {
  for_each = local.solutions

  type      = "Microsoft.OperationsManagement/solutions@2015-11-01-preview"
  parent_id = azapi_resource.logs_group.id
  name      = "${each.key}(${azapi_resource.workspace.name})"
  location  = local.location
  tags      = local.tags

  body = {
    plan = {
      name          = "${each.key}(${azapi_resource.workspace.name})"
      publisher     = "Microsoft"
      product       = "OMSGallery/${each.key}"
      promotionCode = ""
    }
    properties = {
      workspaceResourceId = azapi_resource.workspace.id
    }
  }

  # この API バージョンは、azapi が持つ定義と形が合わないことがある。
  schema_validation_enabled = false

  retry = {
    error_message_regex = concat(module.config.retry.transport, local.retry_not_ready)
  }

  depends_on = [azapi_resource_action.provider]
}

resource "azapi_resource" "data_collection_rule" {
  for_each = local.data_collection_rules

  type      = "Microsoft.Insights/dataCollectionRules@2024-03-11"
  parent_id = azapi_resource.logs_group.id
  name      = basename(local.resources.data_collection_rule_ids[each.key])
  location  = local.location
  tags      = local.tags

  body = {
    properties = merge(each.value, { destinations = local.workspace_destination })
  }

  # ソリューションを入れてからテーブルができるまで、数十秒かかる（実環境で確認済み）。
  retry = {
    error_message_regex = concat(module.config.retry.transport, local.retry_not_ready, ["InvalidOutputTable"])
  }

  depends_on = [azapi_resource_action.provider, azapi_resource.solution]
}
