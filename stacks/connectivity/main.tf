# ネットワークの土台。接続用サブスクリプションに置く。
#
# - ネットワークの管理（Azure Virtual Network Manager）: アドレスのプール、ハブとスポークの接続、
#   組織共通の拒否ルール
# - リージョンごとのハブ VNet
# - Private Link 用の Private DNS ゾーンと、カスタムのゾーンを置くリソースグループ（dns.tf）
# - 接続用サブスクリプションの、共通の設定（subscription-settings.tf）
#
# 名前と ID は modules/config が命名規則から組み立てる。払い出しとポリシーのスタックは、同じ値を使う。
# ポリシーは、このスタックの後に apply される（ここで作るゾーンを対象に、修復用の ID へロールを割り当てるため）。
#
# ファイアウォール、Bastion、ゲートウェイ、DNS Private Resolver、DDoS 保護プランは、production だけの部品
# （hub.tf。切り替え項目で置くかを決める）。free のハブは、サブネットのない VNet になる。

module "config" {
  source     = "../../modules/config"
  config_dir = "${path.root}/../../config"
}

locals {
  stack_name = "connectivity"
  stack      = one([for stack in module.config.stacks : stack if stack.name == local.stack_name])

  root_id   = module.config.root_id
  location  = module.config.primary_region
  tags      = module.config.tags
  toggles   = module.config.toggles
  resources = module.config.platform_resources
  regions   = local.resources.network_regions

  subscription_id = "/subscriptions/${module.config.subscriptions.connectivity}"
  root_group_id   = module.config.hierarchies["root"].top_resource_id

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

# --- リソースグループ -----------------------------------------------------------

# リージョンごとに 1 つ。ハブ VNet を置く。主リージョンのものには、ネットワークの管理も置く。
resource "azapi_resource" "network_group" {
  for_each = local.regions

  type      = "Microsoft.Resources/resourceGroups@2025-04-01"
  parent_id = local.subscription_id
  name      = basename(each.value.resource_group_id)
  location  = each.key
  tags      = local.tags

  depends_on = [azapi_resource_action.provider]
}

# --- ハブ VNet -----------------------------------------------------------------

# アドレスは、基盤用のプールから割り当てる（設定には、大きさだけを書く）。
resource "azapi_resource" "hub" {
  for_each = local.regions

  type      = "Microsoft.Network/virtualNetworks@2026-03-01"
  parent_id = azapi_resource.network_group[each.key].id
  name      = basename(each.value.hub_virtual_network_id)
  location  = each.key
  tags      = local.tags

  body = {
    properties = {
      addressSpace = {
        ipamPoolPrefixAllocations = [{
          numberOfIpAddresses = "1024"
          pool                = { id = azapi_resource.purpose_pool["${each.key}/platform"].id }
        }]
      }
    }
  }

  response_export_values = ["properties.addressSpace.addressPrefixes"]

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready, local.retry_vnet_busy) }

  # サブネット（hub.tf）は子として作る。VNet の本体を書き直すと、書いていないサブネットが消えるので、
  # 作ったあとは本体とタグを差分の対象にしない。DDoS 保護プランへの関連付けは、ポリシーが行う。
  # タグは、下の hub_tags が持つ。
  lifecycle {
    ignore_changes = [body, tags]
  }
}

# ハブ VNet と GatewaySubnet の経路表（hub.tf）のタグ。どちらも作った後の本体を差分の対象にしないので、
# 設定のタグを変えても本体には届かない。タグだけを書く API（Microsoft.Resources/tags）で書き続ける。
# 本体は書き直さない（書き直すと、サブネットや、払い出しのスタックが足した経路が消える）。
# 今あるタグに重ねて書くので、設定からタグの名前を消しても、ここでは消えない。
locals {
  hub_tagged = merge(
    { for region in keys(local.regions) : "${region}/hub" => { region = region, id = azapi_resource.hub[region].id } },
    { for region, table in azapi_resource.gateway_routes : "${region}/gateway-routes" => { region = region, id = table.id } },
  )
}

resource "azapi_update_resource" "hub_tags" {
  for_each = local.hub_tagged

  type        = "Microsoft.Resources/tags@2024-03-01"
  resource_id = "${each.value.id}/providers/Microsoft.Resources/tags/default"

  body = {
    properties = { tags = local.tags }
  }

  # 同じ VNet への操作は、1 つずつ（サブネットと同じ鍵）。
  locks = [azapi_resource.hub[each.value.region].id]
  retry = { error_message_regex = concat(module.config.retry.transport, ["AnotherOperationInProgress"]) }
}
