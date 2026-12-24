# Microsoft Sentinel（切り替え項目 sentinel。production だけの部品）。
#
# セキュリティ用サブスクリプションに、Sentinel 専用のワークスペースを置く（docs/adr/ADR-0040-sentinel.md）。
# Sentinel の料金は、有効にしたワークスペースに取り込んだ量のすべてに掛かる。運用ログのワークスペース
# （仮想マシンの性能など）とは分け、セキュリティの監視に使うログだけを入れる。
#
# 入れるログ:
# - アクティビティログ（すべてのサブスクリプション。modules/subscription-settings の sentinel.tf）と、
#   管理グループでの操作の記録（下）。Sentinel では、取り込みに費用が掛からない
# - Entra ID の監査ログとサインインログ（entra-logs.tf）
# - Defender for Cloud のアラートは、Defender ポータルの統合で届く（ワークスペースには入れない）
#
# 分析用の保持は 90 日（Sentinel を有効にしたワークスペースでは、90 日まで保持の費用が掛からない）。

locals {
  sentinel = local.toggles.sentinel

  # Sentinel を有効にしたワークスペースで、保持の費用が掛からない日数。
  sentinel_retention_days = 90

  security_subscription_id = "/subscriptions/${module.config.subscriptions.security}"
}

resource "azapi_resource" "security_group" {
  count = local.sentinel ? 1 : 0

  type      = "Microsoft.Resources/resourceGroups@2025-04-01"
  parent_id = local.security_subscription_id
  name      = local.resources.security_resource_group_name
  location  = local.location
  tags      = local.tags

  body = {}
}

resource "azapi_resource" "sentinel_workspace" {
  count = local.sentinel ? 1 : 0

  type      = "Microsoft.OperationalInsights/workspaces@2026-03-01"
  parent_id = azapi_resource.security_group[0].id
  name      = local.resources.sentinel_workspace_name
  location  = local.location
  tags      = local.tags

  body = {
    properties = {
      sku             = { name = "PerGB2018" }
      retentionInDays = local.sentinel_retention_days
      # 取り込み上限は設けない（運用ログのワークスペースと同じ。上限に達すると、攻撃の記録が欠ける）。
      workspaceCapping = { dailyQuotaGb = -1 }
      features = {
        disableLocalAuth                            = true
        enableLogAccessUsingOnlyResourcePermissions = true
      }
      publicNetworkAccessForIngestion = "Enabled"
      publicNetworkAccessForQuery     = "Enabled"
    }
  }

  retry = {
    error_message_regex = concat(module.config.retry.transport, local.retry_not_ready)
  }

  depends_on = [azapi_resource_action.security_provider]
}

# ワークスペースで Sentinel を有効にする。Fusion（複数の段階にわたる攻撃の検出）の分析ルールは、
# 有効にしたときに Azure が置く。
resource "azapi_resource" "sentinel" {
  count = local.sentinel ? 1 : 0

  type      = "Microsoft.SecurityInsights/onboardingStates@2025-09-01"
  parent_id = azapi_resource.sentinel_workspace[0].id
  name      = "default"

  body = {
    properties = {}
  }

  # 登録したばかりのリソースプロバイダーが反映されるまでは、断られる（MissingSubscriptionRegistration）。
  retry = {
    error_message_regex = concat(module.config.retry.transport, local.retry_not_ready)
  }

  depends_on = [azapi_resource_action.security_provider]
}

# Sentinel を有効にすると、Azure がワークスペースにソリューション（SecurityInsights）を入れる。
# Azure はタグを空にして入れる（先に作っておいても、空に上書きする。実環境で確かめた）ので、
# 有効にした後に、共通のタグだけを付け直す。ソリューションは、Sentinel を無効にすると Azure が消す。
# このソリューションで変えられるのは、タグだけ（PATCH）。
resource "azapi_resource_action" "sentinel_solution_tags" {
  count = local.sentinel ? 1 : 0

  type        = "Microsoft.OperationsManagement/solutions@2015-11-01-preview"
  resource_id = "${azapi_resource.security_group[0].id}/providers/Microsoft.OperationsManagement/solutions/SecurityInsights(${azapi_resource.sentinel_workspace[0].name})"
  method      = "PATCH"

  body = {
    tags = local.tags
  }

  # 有効にした直後で、Azure がソリューションを置き終えていないと、まだない（404）と断られる。
  # 待つのは 10 分まで（それでもないなら、待っても現れない）。
  retry = {
    error_message_regex = concat(module.config.retry.transport, ["ResourceNotFound"])
  }

  timeouts {
    create = "10m"
    update = "10m"
  }

  depends_on = [azapi_resource.sentinel]
}

# 管理グループでの操作の記録（ポリシーやロールの割り当てなど）も、Sentinel へ送る。
resource "azapi_resource" "management_group_sentinel_logs" {
  for_each = local.sentinel ? local.management_groups : {}

  type      = "Microsoft.Insights/diagnosticSettings@2021-05-01-preview"
  parent_id = each.value
  name      = local.resources.subscription_settings.sentinel_setting_name

  body = {
    properties = {
      workspaceId = azapi_resource.sentinel_workspace[0].id
      logs = [
        for category in ["Administrative", "Policy"] : { category = category, enabled = true }
      ]
    }
  }

  retry = {
    error_message_regex = concat(module.config.retry.transport, ["AuthorizationFailed"])
  }

  timeouts {
    create = "10m"
  }

  # 同じ管理グループの、運用ログへ送る設定（diagnostics.tf）の後に置く。ゼロからのデプロイでは、
  # 2 本を同じ apply で作る。同じ対象への設定を同時に書かないように、順に作る。
  depends_on = [azapi_resource.sentinel, azapi_resource.management_group_logs]
}
