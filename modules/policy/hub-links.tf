# 利用者のサブスクリプションにある Private DNS ゾーン（サービスが作ったもの）を、ハブの VNet にリンクする割り当て。
# ハブ（リージョン）ごとに 1 つ、landingzones に置く。
#
# - 定義（lib/policy_definitions/Deploy-Private-DNS-Zone-Hub-Link）は、ハブを 1 つ受け取る。
#   DeployIfNotExists の「もうあるか」は、関連するリソースのどれか 1 つが当てはまれば満たされるので、
#   1 つの割り当てでは「すべてのハブにリンクがある」を確かめられない。
# - ハブの数はリージョンの設定で変わる。ライブラリの割り当ては固定なので、ここで作る。
# - 修復用の ID には、ゾーンにリンクを書くロール（landingzones）と、ハブの VNet をリンク先にするロール
#   （ハブの VNet）を与える。後者は、ハブがこのスタックより先にできているので、本番の階層でだけ割り当てる
#   （main.tf の role_assignments_on_ready_resources）。

locals {
  hub_link_definition_id = "${local.group_id_prefix}${local.hierarchy.top_id}/providers/Microsoft.Authorization/policyDefinitions/Deploy-Private-DNS-Zone-Hub-Link"
  hub_link_group_id      = local.hierarchy.groups["landingzones"].id

  # 割り当ての名前は、管理グループでは 24 文字まで。短縮名は 4 文字までなので収まる。
  hub_link_assignments = {
    for region, network in local.resources.network_regions :
    "${local.hub_link_group_id}/Deploy-Hub-Dns-Link-${module.config.regions[region].short_name}" => {
      group_id = local.hub_link_group_id
      name     = "Deploy-Hub-Dns-Link-${module.config.regions[region].short_name}"
      identity = { type = "SystemAssigned" }
      properties = {
        displayName        = "Private DNS ゾーンを、ハブの VNet にリンクする（${region}）"
        description        = "利用者のサブスクリプションにある Private DNS ゾーン（AKS、PostgreSQL、MySQL が作るもの）を、${region} のハブの VNet にリンクする。"
        policyDefinitionId = local.hub_link_definition_id
        enforcementMode    = "Default"
        parameters = {
          hubVirtualNetworkId = { value = network.hub_virtual_network_id }
        }
      }
    }
  }

  # Private DNS ゾーンの共同作成者と、ネットワークの共同作成者（定義の roleDefinitionIds と同じ）。
  hub_link_roles = {
    zones   = "b12aa53e-6015-4669-85d0-8515ebb3ae7f"
    network = "4d97b98b-1d4f-4787-a291-c67834d212e7"
  }
  hub_link_role_assignments = merge([
    for key, item in local.hub_link_assignments : {
      "${key}/${local.hub_link_roles.zones}@${local.group_id_prefix}${item.group_id}" = {
        assignment_key = key
        role_id        = local.hub_link_roles.zones
        scope          = "${local.group_id_prefix}${item.group_id}"
      }
      "${key}/${local.hub_link_roles.network}@${item.properties.parameters.hubVirtualNetworkId.value}" = {
        assignment_key = key
        role_id        = local.hub_link_roles.network
        scope          = item.properties.parameters.hubVirtualNetworkId.value
      }
    }
  ]...)
}
