# ハブのサブネットを、ガードレールの「経路表のないサブネットを拒否する」から外す（本番の階層だけ）。
#
# Enforce-GR-Network0 は、経路表のないサブネットの作成を拒否する（settings.tf の subnetUdr。free でも）。
# ハブのサブネットは、Azure のサービス（ファイアウォール、ゲートウェイ、DNS Private Resolver、Bastion）のためのもので、
# 経路はサービスと基盤が決める（GatewaySubnet には、基盤が経路表を付ける）。
# 経路表を付けると、かえって動かなくなるものがある（AzureFirewallManagementSubnet など）。
#
# 範囲は、接続用サブスクリプション全体。外すのは、このポリシー 1 本だけ。
# - ハブのリソースグループごとに置くと、リージョンを足したときに間に合わない。デプロイは接続のスタックが先なので、
#   新しいリージョンのサブネットが、除外より先に作られて拒否され、このスタックまで進めない
# - 接続のスタックで作ると、削除からのデプロイし直しで間に合わない（そのときは、まだ割り当てがなく、除外を作れない）
# - 接続用サブスクリプションでサブネットを作れるのは、接続のスタックの ID と管理者だけ。利用者と払い出し用の ID には、
#   サブネットを作る権限がない（stacks/bootstrap/roles.tf）。外れるのは、実際にはハブのサブネットだけ
# 部品がない free でも置く。切り替え項目で部品を足すとき、接続のスタックがサブネットを作る前に、外れている必要がある。

locals {
  hub_exemption = var.hierarchy == "root"
}

resource "azapi_resource" "hub_exemption" {
  count = local.hub_exemption ? 1 : 0

  type      = "Microsoft.Authorization/policyExemptions@2026-01-01-preview"
  parent_id = "/subscriptions/${module.config.subscriptions.connectivity}"
  name      = "hub-subnets-without-route-table"

  body = {
    properties = {
      policyAssignmentId           = azapi_resource.assignment["${local.hierarchy.groups["platform"].id}/Enforce-GR-Network0"].id
      exemptionCategory            = "Mitigated"
      displayName                  = "ハブのサブネットの経路表"
      description                  = "ハブのサブネットは Azure のサービスのためのもの。経路はサービスと基盤が決める（GatewaySubnet には基盤が経路表を付ける）。接続用サブスクリプションでサブネットを作れるのは、接続のスタックと管理者だけ。"
      policyDefinitionReferenceIds = ["Deny-Subnet-Without-Udr"]
    }
  }

  response_export_values = []
  retry = merge(local.retry, {
    error_message_regex = concat(local.retry.error_message_regex, ["PolicyAssignmentNotFound"])
  })
}
