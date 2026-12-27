# Databricks のアカウント（会社に 1 つ）の側で決めるもの。
#
# Azure の権限では触れない。パイプラインの ID を、アカウントの管理者にしておく
# （会社で初めて使うときに 1 回だけ。手順は docs/operations/OPS-004-vending.md）。
# リソースごとに workspace_id を書けば、ワークスペースの中のものも、アカウントの接続 1 つで作れる。

locals {
  account      = "accounts/${var.account_id}"
  workspace_id = azapi_resource.workspace.output.properties.workspaceId

  everywhere = { all_ip_ranges = true }
  api = {
    workspace_api = { scopes = ["all-apis"], scope_qualifier = "API_SCOPE_QUALIFIER_ALL" }
  }
}

# 通信の決まり。2026-12-17 より後に作ったアカウントは、書いていない相手からの API を、すべて断る。
resource "databricks_account_network_policy" "this" {
  account_id        = var.account_id
  network_policy_id = "${var.name}-${local.suffix}"

  # 計算から外へ。書いた接続先と、登録したデータの場所だけ。
  egress = {
    network_access = {
      restriction_mode = "RESTRICTED_ACCESS"
      allowed_internet_destinations = [
        for host in var.hosts : { destination = host, internet_destination_type = "DNS_NAME" }
      ]
      policy_enforcement = { enforcement_mode = "ENFORCED" }
    }
  }

  # ほかのワークスペースとの間。別の決まりは作らず、下の「外から中へ」と、上の「外へ」に従う（既定の値）。
  # 書かないと、Databricks が返す既定の値を、プロバイダーがエラーにする（1.149 で確認）。
  cross_workspace_policy = { restriction_mode = "COMPATIBILITY_MODE" }

  # 外から中へ。どれも、Entra ID でのサインインが要る。
  ingress = {
    public_access = {
      restriction_mode = "RESTRICTED_ACCESS"
      allow_rules = concat(
        [
          # ブラウザーで開く画面。
          { label = "browser", origin = local.everywhere, destination = { workspace_ui = { all_destinations = true } } },
          # アプリと、パイプライン。GitHub の実行環境は、アドレスが決まっていない。
          {
            label          = "service-principals"
            origin         = local.everywhere
            destination    = local.api
            authentication = { identity_type = "IDENTITY_TYPE_ALL_SERVICE_PRINCIPALS" }
          },
          # Power BI のサービスからの、レポートの更新。
          { label = "power-bi", origin = { managed_client_application = { name = "powerbi" } }, destination = local.api },
        ],
        # 利用者の手元の道具（Power BI Desktop、VS Code、SQL の道具など）。書いた範囲からだけ。
        [for ranges in [var.client_ranges] : {
          label       = "client-tools"
          origin      = { included_ip_ranges = { ip_ranges = ranges } }
          destination = local.api
        } if length(ranges) > 0],
      )
    }
  }

  lifecycle {
    # ワークスペースを消してから 2 分ほどは、「まだ付いている」と断られて、消せない（2026-12-27、実環境で確認）。
    # 基盤の削除では、後片づけの手順が消す（alzkit databricks remove-policies）。残っても、何にも効かない。
    destroy = false
  }
}

resource "databricks_workspace_network_option" "this" {
  workspace_id      = tonumber(local.workspace_id)
  network_policy_id = databricks_account_network_policy.this.network_policy_id
}

# --- パイプラインの ID と、チームのグループ ------------------------------------------

# Entra ID のものを、Databricks のアカウントで使えるようにし、その番号を引く。
data "databricks_account_iam_external_service_principal_v2" "pipeline" {
  count = var.databricks_readable ? 1 : 0

  name = "${local.account}/external-service-principals/${var.administrator_id}"
}

data "databricks_account_iam_external_group_v2" "team" {
  for_each = var.databricks_readable ? var.teams : {}

  name = "${local.account}/external-groups/${each.value.group_id}"
}

# 番号を控える。PR の plan は Databricks を読めないので、控えた値で比べる。控えがまだないものは、
# 「適用するまで分からない」値にする（timestamp() は、plan では値が決まらない。読めるときは使わない）。
resource "terraform_data" "pipeline_id" {
  input            = var.databricks_readable ? data.databricks_account_iam_external_service_principal_v2.pipeline[0].internal_id : timestamp()
  triggers_replace = [var.administrator_id]

  lifecycle {
    ignore_changes = [input]
  }
}

resource "terraform_data" "group_id" {
  for_each = var.teams

  input            = var.databricks_readable ? data.databricks_account_iam_external_group_v2.team[each.key].internal_id : timestamp()
  triggers_replace = [each.value.group_id]

  lifecycle {
    ignore_changes = [input]
  }
}

# パイプラインの ID は、アカウントの管理者だが、ワークスペースの中を触るには、割り当ても要る。
resource "databricks_mws_permission_assignment" "pipeline" {
  workspace_id = tonumber(local.workspace_id)
  principal_id = tonumber(terraform_data.pipeline_id.output)
  permissions  = ["ADMIN"]
}

# チームは、管理者にしない。計算の大きさや、通信の決まりは、チームには変えられない。
resource "databricks_account_iam_workspace_assignment_v2" "team" {
  for_each = var.teams

  parent       = "${local.account}/workspaces/${local.workspace_id}"
  principal_id = tonumber(terraform_data.group_id[each.key].output)
  entitlements = ["DATABRICKS_SQL_ACCESS", "WORKSPACE_ACCESS"]

  depends_on = [databricks_mws_permission_assignment.pipeline]
}
