# 払い出しの VNet を、ハブのファイアウォールに通すための部品（ファイアウォールがあるとき。docs/design/DES-006 7 章）。
#
# - 経路表は、プロファイルによらず作る（network.tf）。ファイアウォールがある構成では、AVNM のルーティング構成が、
#   既定の経路（0.0.0.0/0 → ファイアウォール）を書き足す（corp だけ）
# - DNS: corp の VNet の DNS を、そのリージョンのファイアウォールの DNS プロキシに向ける。ファイアウォールがないときと、
#   AI ワークロード用の VNet は、Azure の既定に戻す（DNS は基盤が持つ。利用者は変えない。docs/adr/ADR-0045）
# - GatewaySubnet の経路: ゲートウェイがあるとき、オンプレミスから corp の VNet への通信を、ファイアウォールに通す
# - ルール: 定義の firewall_rules を、そのリージョンのファイアウォールのポリシーに、払い出しごとのルールのまとまりとして入れる。
#   送信元（outbound）と宛先（inbound）は、この払い出しの VNet の範囲を入れた IP グループ。
#   AI ワークロード用の VNet には、エージェントが Entra ID にサインインする通信のルールを足す。
#   AI の一式があれば、社内から AI の入口へ、エージェントから外のツールへのルールも足す（services.tf）
#
# 接続用サブスクリプションに作るもの（GatewaySubnet の経路、IP グループ、ルールのまとまり）は、vending の ID の
# 接続用サブスクリプションのロール（bootstrap の vending_network）で作る。

locals {
  corp    = try(local.definition.management_group, null) == "corp"
  gateway = module.config.hub_gateway

  # 基盤を削除しているあいだは、ハブもファイアウォールもないので、読まない（var.platform_deployed）。
  firewall_networks = var.platform_deployed && local.toggles.firewall && local.corp ? local.networks : {}

  firewall_rules = try(local.definition.firewall_rules, [])
  # AI ワークロード用の VNet に足すルール（modules/config の ai_network。{region} を、そのリージョンの名前にする）。
  ai_firewall_rules = {
    for region in keys(local.firewall_networks) : region => [
      for rule in module.config.ai_network.firewall_rules : merge(
        rule, can(rule.fqdns) ? { fqdns = [for fqdn in rule.fqdns : replace(fqdn, "{region}", region)] } : {}
      )
    ] if local.networks[region].ai
  }
  region_rules = {
    for region in keys(local.firewall_networks) : region => concat(
      local.firewall_rules,
      try(local.ai_firewall_rules[region], []),
      [for rule in local.ai_service_rules : rule if region == local.ai_region],
    )
  }
  ruled_networks = { for region, network in local.firewall_networks : region => network if length(local.region_rules[region]) > 0 }

  # ファイアウォールのプライベート IP。ファイアウォールは読まず、ハブの範囲から、接続のスタックと同じ式で出す
  # （ファイアウォールを足す変更の plan では、まだファイアウォールがない。ハブの VNet は、どのプロファイルにもある）。
  # 接続のスタックが、作ったファイアウォールの IP がこれと同じことを確かめる。
  firewall_subnet = module.config.hub_network.subnet_layout.AzureFirewallSubnet
  firewall_ip = {
    for region, hub in data.azapi_resource.hub :
    region => cidrhost(
      cidrsubnet(hub.output.properties.addressSpace.addressPrefixes[0], local.firewall_subnet.newbits, local.firewall_subnet.index),
      module.config.hub_network.firewall_host,
    )
  }
  # VNet の範囲（広げて離れた範囲を足すと、2 つ以上）。広げる apply の中で、広げた後の範囲になる。
  network_prefixes = {
    for region in keys(local.networks) : region => azapi_update_resource.network[region].output.properties.addressSpace.addressPrefixes
  }

  # GatewaySubnet の経路は、VNet の範囲を、払い出したときの大きさ（network.tf の network_unit）の区切りに分けて、
  # 1 つずつ書く。ピアリングの経路（VNet の範囲ごと）より長いか同じ長さなので、経路表の経路が勝つ。
  # 区切りの数は定義の大きさで決まるので、広げる plan でも、経路の数（キー）が分かる。
  gateway_routes = merge([
    for region, network in(local.gateway ? local.firewall_networks : {}) : {
      for index in range(pow(2, terraform_data.network_unit[region].input - network.size)) : "${region}/${index}" => {
        region = region
        short  = network.short
        index  = index
      }
    }
  ]...)
  gateway_route_prefixes = {
    for region in keys(local.gateway ? local.firewall_networks : {}) : region => flatten([
      for prefix in local.network_prefixes[region] : [
        for index in range(pow(2, terraform_data.network_unit[region].input - tonumber(split("/", prefix)[1]))) :
        cidrsubnet(prefix, terraform_data.network_unit[region].input - tonumber(split("/", prefix)[1]), index)
      ]
    ])
  }

  # ファイアウォールのポリシーとルールのまとまりは、同時に 1 つしか変えられない（ほかの払い出しと、接続のスタック）。
  retry_policy_busy = module.config.retry.policy_busy
}

data "azapi_resource" "hub" {
  for_each = local.firewall_networks

  type                   = "Microsoft.Network/virtualNetworks@2026-03-01"
  resource_id            = local.resources.network_regions[each.key].hub_virtual_network_id
  response_export_values = ["properties.addressSpace.addressPrefixes"]
}

# --- GatewaySubnet の経路 ---------------------------------------------------------

resource "azapi_resource" "gateway_route" {
  for_each = local.gateway_routes

  type      = "Microsoft.Network/routeTables/routes@2026-03-01"
  parent_id = local.resources.network_regions[each.value.region].gateway_route_table_id
  # 最初の区切りは、広げられるようにする前と同じ名前（作り直さない）。
  name = each.value.index == 0 ? "${var.name}-${each.value.short}" : "${var.name}-${each.value.short}-${each.value.index}"

  body = {
    properties = {
      addressPrefix    = local.gateway_route_prefixes[each.value.region][each.value.index]
      nextHopType      = "VirtualAppliance"
      nextHopIpAddress = local.firewall_ip[each.value.region]
    }
  }

  lifecycle {
    precondition {
      condition     = length(local.gateway_route_prefixes[each.value.region]) == pow(2, terraform_data.network_unit[each.value.region].input - local.networks[each.value.region].size)
      error_message = "VNet の範囲が、払い出したときの大きさの区切りで分けられません。範囲を確かめてください。"
    }
  }

  # ほかの払い出しも、同じ経路表に経路を足す。
  retry = { error_message_regex = concat(module.config.retry.transport, ["AnotherOperationInProgress", "RetryableError"]) }
}

# --- ファイアウォールのルール -----------------------------------------------------

# この払い出しの VNet の範囲。ルールの送信元（outbound）と宛先（inbound）に使う。
resource "azapi_resource" "ip_group" {
  for_each = local.ruled_networks

  type      = "Microsoft.Network/ipGroups@2026-03-01"
  parent_id = local.resources.network_regions[each.key].resource_group_id
  name      = "ipg-${var.name}-${each.value.short}"
  location  = each.key
  tags      = merge(local.tags, { landing_zone = var.name })

  body = {
    properties = {
      ipAddresses = local.network_prefixes[each.key]
    }
  }

  # IP グループを変えると、参照しているポリシーも更新される。その間は変えられない。
  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_policy_busy) }

  # 下のルールのまとまりと同じ順番待ちに並ぶので、待つ長さもそろえる。
  timeouts {
    create = "60m"
    update = "60m"
    delete = "60m"
  }
}

module "firewall_rules" {
  source   = "../../modules/firewall-rules"
  for_each = local.ruled_networks

  rules               = local.region_rules[each.key]
  sources             = { ip_groups = [azapi_resource.ip_group[each.key].id] }
  inbound_destination = azapi_resource.ip_group[each.key].id
}

resource "azapi_resource" "firewall_rules" {
  for_each = local.ruled_networks

  type      = "Microsoft.Network/firewallPolicies/ruleCollectionGroups@2026-03-01"
  parent_id = local.resources.network_regions[each.key].firewall_policy_id
  # 共通ルール（rcg-<root_id>-common）と重ならないよう、lz- を付ける。
  name = "rcg-lz-${var.name}"

  body = {
    properties = {
      # 共通ルール（200）の後。どれも許可のルールなので、順番で結果は変わらない。払い出しどうしは同じ優先度でよい。
      priority        = 20000
      ruleCollections = module.firewall_rules[each.key].rule_collections
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_policy_busy) }

  timeouts {
    create = "60m"
    update = "60m"
    delete = "60m"
  }
}
