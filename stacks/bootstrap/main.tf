# 常設部分の土台。基盤を削除しても残す。
#
# - スタックごとの state の置き場所
# - スタックを apply する CI 用の ID と、GitHub Actions の環境への信頼
# - それらの ID と、ポータルの ID へのロール割り当て
#
# テナントの管理者にしか与えられない権限が要る CI 用の ID（下の seed_identities）、ポータルの ID、
# state 用のストレージアカウント、最上位の管理グループは、種まきが作る。このスタックはそれらを変更しない。

module "config" {
  source     = "../../modules/config"
  config_dir = "${path.root}/../../config"
}

locals {
  control = module.config.control_plane
  portal  = module.config.portal
  tags    = module.config.tags

  # 種まきが作った ID（src/alzkit/seed.py の IDENTITIES）。このスタックは読むだけ。
  # Microsoft Graph、Entra ID の診断設定、請求の権限は、テナントの管理者にしか与えられない。
  seed_identities = toset(["plan", "bootstrap", "directory", "management", "vending"])

  # スタックと、それを apply する ID（config/stacks.yaml）。ID の名前は、GitHub の環境の名前と同じ。
  # このスタック自身の state の置き場所と ID は種まきが作るので、ここでは作らない。
  stacks = {
    for stack in module.config.stacks : stack.name => stack.identity if stack.name != "bootstrap"
  }
  identities = setsubtract(toset(values(local.stacks)), local.seed_identities)

  anchors                 = { for key, hierarchy in module.config.hierarchies : key => hierarchy.top_resource_id }
  state_containers_parent = "${local.control.state_storage_account_id}/blobServices/default"
}

# --- state の置き場所 ---------------------------------------------------------

resource "azapi_resource" "state_container" {
  for_each = local.stacks

  type      = "Microsoft.Storage/storageAccounts/blobServices/containers@2026-09-01"
  parent_id = local.state_containers_parent
  name      = "${module.config.state_container_prefix}${each.key}"

  body = {
    properties = {
      publicAccess = "None"
    }
  }
}

# --- CI 用の ID ---------------------------------------------------------------

resource "azapi_resource" "identity" {
  for_each = local.identities

  type      = "Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30"
  parent_id = local.control.resource_group_id
  name      = "${basename(local.control.cicd_identity_id_prefix)}${each.key}"
  location  = local.control.location
  tags      = local.tags

  body = {}

  response_export_values = ["properties.principalId", "properties.clientId"]
}

# このリポジトリの、同じ名前の環境で、main の内容で動く apply のジョブだけを信頼する。
# ブランチに置いたコードやワークフローからは、ID を使えない。シークレットは発行しない。
# 条件を式で書く形（柔軟なフェデレーション資格情報）は、プレビュー版の API にしかない。
resource "azapi_resource" "federated_credential" {
  for_each = local.identities

  type      = "Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2025-05-31-preview"
  parent_id = azapi_resource.identity[each.key].id
  name      = "github"

  body = {
    properties = {
      issuer    = "https://token.actions.githubusercontent.com"
      audiences = ["api://AzureADTokenExchange"]
      claimsMatchingExpression = {
        languageVersion = 1
        value = join(" and ", [
          "claims['sub'] eq '${module.config.oidc_subject_prefix}${each.key}'",
          module.config.oidc_main_only,
        ])
      }
    }
  }
}

# ポータルの CI 用の ID は、main の内容で動くエージェントの評価（agents.yaml。配る前と週 1 回）も信頼する。
# 評価のための配置を置いて消し、エージェントに聞き、結果を置く。どれも、ポータルの ID がもともと持つ権限。
# 同じ ID の資格情報は、同時に書けないので、上の資格情報の後に作る。
resource "azapi_resource" "evaluation_credential" {
  type      = "Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials@2025-05-31-preview"
  parent_id = azapi_resource.identity["portal"].id
  name      = "github-agents"

  body = {
    properties = {
      issuer    = "https://token.actions.githubusercontent.com"
      audiences = ["api://AzureADTokenExchange"]
      claimsMatchingExpression = {
        languageVersion = 1
        value = join(" and ", [
          "claims['sub'] eq '${module.config.oidc_subject_prefix}portal'",
          module.config.oidc_evaluation_only,
        ])
      }
    }
  }

  depends_on = [azapi_resource.federated_credential]
}

# --- 種まきが作った ID ---------------------------------------------------------

# ポータル（Container App）が、Azure を読むのに使う。
data "azapi_resource" "portal_identity" {
  type        = "Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30"
  resource_id = local.portal.identity_id

  response_export_values = ["properties.principalId"]
}

data "azapi_resource" "seed_identity" {
  for_each = local.seed_identities

  type        = "Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30"
  resource_id = "${local.control.cicd_identity_id_prefix}${each.key}"

  response_export_values = ["properties.principalId"]
}

# --- 常設部分のサブスクリプションの予算 ---------------------------------------
#
# 金額は config/settings.yaml の budgets.control_plane（請求の通貨）。書いていなければ作らない。
# 基盤用サブスクリプションの予算（management スタック）と同じ通知で、基盤を削除しても残す。

resource "azapi_resource" "control_plane_budget" {
  count = module.config.control_plane_budget == null ? 0 : 1

  type      = "Microsoft.Consumption/budgets@2026-06-01"
  parent_id = "/subscriptions/${local.control.subscription_id}"
  name      = "budget-${module.config.root_id}-control-plane"

  body = {
    properties = {
      category  = "Cost"
      amount    = module.config.control_plane_budget
      timeGrain = "Monthly"
      timePeriod = {
        # 作るときは、その月の初日でなければならない（過去の月は Azure が拒否する）。
        # 作ったあとは変えない（下の ignore_changes）。
        startDate = formatdate("YYYY-MM-01'T'00:00:00Z", plantimestamp())
      }
      notifications = {
        for name, notification in module.config.budget_notifications : name => {
          enabled       = true
          operator      = "GreaterThan"
          threshold     = notification.threshold
          thresholdType = notification.type
          contactEmails = module.config.contacts.platform_alerts
          locale        = "ja-jp"
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [body.properties.timePeriod]
  }
}
