# ハブに置く、production だけの部品。どれも切り替え項目（config/profiles/*.yaml の toggles）で置くかを決める。
#
# - Azure Firewall（firewall）: ゾーン冗長、管理 NIC、DNS プロキシ。ポリシーはリージョンごとに 1 つで、
#   共通ルール（config/settings.yaml の firewall_rules）を同じ定義から入れる。払い出しごとのルールは、
#   払い出しのスタックが、同じポリシーにルールのまとまりとして足す
# - ExpressRoute ゲートウェイ、VPN ゲートウェイ（expressroute_gateway、vpn_gateway）。GatewaySubnet に経路表を付け、
#   払い出しのスタックが、スポークごとの正確なプレフィックスで、ファイアウォールへの経路を足す
# - DNS Private Resolver（dns_private_resolver）: 受け口と送り口、転送ルール（config/settings.yaml の dns_forwarding_rules）。
#   ファイアウォールがあれば、DNS プロキシの問い合わせ先にする
# - Azure Bastion（bastion）
# - DDoS ネットワーク保護プラン（ddos_protection が network）。VNet への関連付けはポリシーが行う
#
# サブネットの範囲は、ハブに割り当てられた範囲（/22）から、決まった位置で切り出す。部品を足しても外しても、
# ほかのサブネットの範囲は動かない。
#
# 同じ VNet への操作は、Azure が 1 つずつしか受け付けない。サブネット、DNS Private Resolver、ファイアウォール、
# ゲートウェイ（ExpressRoute と VPN は同時に作る）、Bastion の順に、depends_on で並べる。
# 同時に作るものと、順番の外にあるもの（フローログなど）が重なったときは、retry でやり直す。

locals {
  gateway = module.config.hub_gateway

  # サブネットを置くか。位置は module.config の hub_network。
  hub_subnet_enabled = {
    AzureFirewallSubnet           = local.toggles.firewall
    AzureFirewallManagementSubnet = local.toggles.firewall
    GatewaySubnet                 = local.gateway
    AzureBastionSubnet            = local.toggles.bastion
    snet-dns-in                   = local.toggles.dns_private_resolver
    snet-dns-out                  = local.toggles.dns_private_resolver
  }
  hub_subnets = merge([
    for region in keys(local.regions) : {
      for name, layout in module.config.hub_network.subnet_layout : "${region}/${name}" => merge(layout, {
        region = region
        name   = name
        prefix = cidrsubnet(azapi_resource.hub[region].output.properties.addressSpace.addressPrefixes[0], layout.newbits, layout.index)
      })
      if local.hub_subnet_enabled[name]
    }
  ]...)

  # サブネットに付ける NSG。強制しているガードレール（Enforce-GR-Network0 の Deny-Subnet-Without-NSG）は、
  # ゲートウェイ、ファイアウォール、Route Server のサブネットのほかに、NSG のないサブネットを作らせない
  # （2026-12-20、実環境で Bastion と DNS Private Resolver のサブネットが拒否された）。
  hub_subnet_nsg = {
    AzureBastionSubnet = "bas"
    snet-dns-in        = "dns"
    snet-dns-out       = "dns"
  }
  hub_nsgs = merge(
    { for region, short in local.hub_regions.bastion : "${region}/bas" => { region = region, kind = "bas", short = short } },
    { for region, short in local.hub_regions.resolver : "${region}/dns" => { region = region, kind = "dns", short = short } },
  )

  # Bastion のサブネットに要る規則（Microsoft の文書「Azure Bastion の NSG アクセス」のとおり）。
  # 外からは HTTPS だけを受け、仮想マシンへは SSH と RDP だけで出る。
  bastion_rules = [
    for rule in [
      { name = "AllowHttpsInbound", direction = "Inbound", priority = 120, protocol = "Tcp", from = "Internet", to = "*", ports = ["443"] },
      { name = "AllowGatewayManagerInbound", direction = "Inbound", priority = 130, protocol = "Tcp", from = "GatewayManager", to = "*", ports = ["443"] },
      { name = "AllowAzureLoadBalancerInbound", direction = "Inbound", priority = 140, protocol = "Tcp", from = "AzureLoadBalancer", to = "*", ports = ["443"] },
      { name = "AllowBastionHostCommunicationInbound", direction = "Inbound", priority = 150, protocol = "*", from = "VirtualNetwork", to = "VirtualNetwork", ports = ["8080", "5701"] },
      { name = "AllowSshRdpOutbound", direction = "Outbound", priority = 100, protocol = "*", from = "*", to = "VirtualNetwork", ports = ["22", "3389"] },
      { name = "AllowAzureCloudOutbound", direction = "Outbound", priority = 110, protocol = "Tcp", from = "*", to = "AzureCloud", ports = ["443"] },
      { name = "AllowBastionHostCommunicationOutbound", direction = "Outbound", priority = 120, protocol = "*", from = "VirtualNetwork", to = "VirtualNetwork", ports = ["8080", "5701"] },
      { name = "AllowHttpOutbound", direction = "Outbound", priority = 130, protocol = "*", from = "*", to = "Internet", ports = ["80"] },
      ] : {
      name = rule.name
      properties = {
        direction                = rule.direction
        priority                 = rule.priority
        access                   = "Allow"
        protocol                 = rule.protocol
        sourceAddressPrefix      = rule.from
        sourcePortRange          = "*"
        destinationAddressPrefix = rule.to
        destinationPortRanges    = rule.ports
      }
    }
  ]

  short = { for region in keys(local.regions) : region => module.config.regions[region].short_name }
  hub_regions = {
    firewall = local.toggles.firewall ? local.short : {}
    gateway  = local.gateway ? local.short : {}
    bastion  = local.toggles.bastion ? local.short : {}
    resolver = local.toggles.dns_private_resolver ? local.short : {}
  }

  # 外から来る通信を受けるパブリック IP。
  public_ips = merge([
    for part, enabled in {
      afw      = local.toggles.firewall
      afw-mgmt = local.toggles.firewall
      er       = local.toggles.expressroute_gateway
      vpn      = local.toggles.vpn_gateway
      bas      = local.toggles.bastion
      } : {
      for region, short in local.short : "${region}/${part}" => { region = region, name = "pip-${local.root_id}-${part}-${short}" }
    }
    if enabled
  ]...)

  # ゾーンのあるリージョンでは、ゾーン冗長にする。ゾーンの有無は、Azure に問い合わせる。
  availability_zones = {
    for region in keys(local.regions) : region => (
      length(try(one([for item in data.azapi_resource_action.locations.output.value : item if item.name == region]).availabilityZoneMappings, [])) > 0
      ? ["1", "2", "3"] : []
    )
  }
  zoned = { for region, zones in local.availability_zones : region => length(zones) > 0 ? { zones = zones } : {} }

  # ファイアウォールのプライベート IP。ルーティング構成と、払い出し（スポークの DNS、ゲートウェイの経路）が使う。
  # Azure は、AzureFirewallSubnet の予約の次のアドレスを渡す。払い出しのスタックは、ファイアウォールを読まずに、
  # 同じ式で IP を出す（ファイアウォールを足す変更の plan では、まだファイアウォールがない）。
  # 作ったファイアウォールの IP がこれと違えば、apply を止める（azapi_resource.firewall の postcondition）。
  firewall_private_ip = {
    for region in keys(local.hub_regions.firewall) :
    region => cidrhost(local.hub_subnets["${region}/AzureFirewallSubnet"].prefix, module.config.hub_network.firewall_host)
  }

  # ファイアウォールのポリシーとルールのまとまりは、同時に 1 つしか変えられない。待ってやり直す。
  retry_policy_busy = module.config.retry.policy_busy

  # 同じ VNet を使う操作が重なったときに、Azure が返すコード。待ってやり直す。
  # 3 つ目は、参照先（サブネットなど）を、ほかの操作が更新している途中のとき。参照先が失敗の状態（Failed）の
  # ときは、待っても直らないので、やり直さない（文面の「in Updating state」まで見る）。
  retry_vnet_busy = [
    "AnotherOperationInProgress",
    "InUseSubnetCannotBeUpdated",
    "(?s)ReferencedResourceNotProvisioned.*in Updating state",
  ]
}

data "azapi_resource_action" "locations" {
  type                   = "Microsoft.Resources/subscriptions@2022-12-01"
  resource_id            = local.subscription_id
  action                 = "locations"
  method                 = "GET"
  response_export_values = ["value"]
}

# --- サブネット -----------------------------------------------------------------

resource "azapi_resource" "hub_subnet" {
  for_each = local.hub_subnets

  type      = "Microsoft.Network/virtualNetworks/subnets@2026-03-01"
  parent_id = azapi_resource.hub[each.value.region].id
  name      = each.value.name

  body = {
    properties = merge(
      { addressPrefix = each.value.prefix },
      each.value.name == "GatewaySubnet" && local.toggles.firewall ? { routeTable = { id = azapi_resource.gateway_routes[each.value.region].id } } : {},
      contains(keys(local.hub_subnet_nsg), each.value.name) ? {
        networkSecurityGroup = { id = azapi_resource.hub_nsg["${each.value.region}/${local.hub_subnet_nsg[each.value.name]}"].id }
      } : {},
      each.value.delegation == null ? {} : {
        delegations = [{ name = "resolver", properties = { serviceName = each.value.delegation } }]
      },
    )
  }

  # 同じ VNet への変更は、同時に 1 つだけ。
  locks = [azapi_resource.hub[each.value.region].id]
  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_vnet_busy) }
}

# ハブのサブネットの NSG。DNS Private Resolver のサブネットは、既定の規則（VNet の中とピアリング先からは通す）だけでよい。
resource "azapi_resource" "hub_nsg" {
  for_each = local.hub_nsgs

  type      = "Microsoft.Network/networkSecurityGroups@2026-03-01"
  parent_id = azapi_resource.network_group[each.value.region].id
  name      = "nsg-${local.root_id}-${each.value.kind}-${each.value.short}"
  location  = each.value.region
  tags      = local.tags

  body = {
    properties = { securityRules = each.value.kind == "bas" ? local.bastion_rules : [] }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready, local.retry_vnet_busy) }
}

# GatewaySubnet の経路表。オンプレミスからスポークへの通信を、ファイアウォールに通す。
# 経路は、払い出しのスタックが、スポークごとに足す（このスタックは、経路表だけを持つ）。
resource "azapi_resource" "gateway_routes" {
  for_each = local.toggles.firewall ? local.hub_regions.gateway : {}

  type      = "Microsoft.Network/routeTables@2026-03-01"
  parent_id = azapi_resource.network_group[each.key].id
  name      = basename(local.regions[each.key].gateway_route_table_id)
  location  = each.key
  tags      = local.tags

  body = {
    properties = {
      # ゲートウェイが学んだ経路は、そのまま使う。
      disableBgpRoutePropagation = false
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready, local.retry_vnet_busy) }

  # 経路は、払い出しのスタックが子として足す。ここで本体を書き直すと、経路が消える。
  # タグは、main.tf の hub_tags が持つ。
  lifecycle {
    ignore_changes = [body, tags]
  }
}

resource "azapi_resource" "public_ip" {
  for_each = local.public_ips

  type      = "Microsoft.Network/publicIPAddresses@2026-03-01"
  parent_id = azapi_resource.network_group[each.value.region].id
  name      = each.value.name
  location  = each.value.region
  tags      = local.tags

  body = merge(local.zoned[each.value.region], {
    sku = { name = "Standard", tier = "Regional" }
    properties = merge(
      { publicIPAllocationMethod = "Static", publicIPAddressVersion = "IPv4" },
      # DDoS IP 保護（パブリック IP 単位）。network のときは、VNet のプランに入る。
      local.toggles.ddos_protection == "ip" ? { ddosSettings = { protectionMode = "Enabled" } } : {},
    )
  })

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready, local.retry_vnet_busy) }
}

# --- Azure Firewall ---------------------------------------------------------------

# ポリシーの名前には SKU が入る（afwp-<root_id>-<短縮名>-<SKU>）。SKU を変えると、名前が変わるので、新しい SKU の
# ポリシーを先に作り、ファイアウォールの SKU とポリシーを 1 回の更新で切り替えてから、古いポリシーを消す（ADR-0049）。
# 上の SKU のポリシーは、下の SKU のファイアウォールに付けられない（Microsoft の文書）ため、同じポリシーの SKU は変えない。
# 払い出しごとのルールは、古いポリシーと一緒に消え、同じ実行の払い出しのスタックが、新しいポリシーに作り直す。
resource "azapi_resource" "firewall_policy" {
  for_each = local.hub_regions.firewall

  type      = "Microsoft.Network/firewallPolicies@2026-03-01"
  parent_id = azapi_resource.network_group[each.key].id
  name      = basename(local.regions[each.key].firewall_policy_id)
  location  = each.key
  tags      = local.tags

  body = {
    properties = merge(
      {
        sku = { tier = local.toggles.firewall_sku }
        # 脅威インテリジェンスで既知の悪い宛先は、拒否する。
        threatIntelMode = "Deny"
        # スポークの DNS は、ファイアウォールに向ける。ハブにリンクした Private DNS ゾーンを引き、
        # network のルールで名前（FQDN）を使えるようにする。DNS Private Resolver があれば、そこへ問い合わせる。
        dnsSettings = {
          enableProxy = true
          servers     = local.toggles.dns_private_resolver ? [azapi_resource.resolver_inbound[each.key].output.properties.ipConfigurations[0].privateIpAddress] : []
        }
      },
      # 侵入の検知と防止（Premium だけ）。検知したら拒否する。
      local.toggles.firewall_sku == "Premium" ? { intrusionDetection = { mode = "Deny" } } : {},
    )
  }

  # DNS Private Resolver がないときは、ハブの VNet などを待たずに、リソースグループのすぐ後に作る。
  # 登録したばかりのリソースプロバイダーが行き渡るのも、ここで待つ。
  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready, local.retry_policy_busy) }

  lifecycle {
    create_before_destroy = true
  }
}

module "common_firewall_rules" {
  source   = "../../modules/firewall-rules"
  for_each = local.hub_regions.firewall

  rules = module.config.firewall_rules
  # 送信元を書いていない共通ルールは、そのリージョンのすべてのスポーク（払い出し用のプール）から。
  sources = { addresses = [local.regions[each.key].ipam_pools.landingzones.address_prefix] }
}

resource "azapi_resource" "common_firewall_rules" {
  for_each = { for region, short in local.hub_regions.firewall : region => short if length(module.config.firewall_rules) > 0 }

  type      = "Microsoft.Network/firewallPolicies/ruleCollectionGroups@2026-03-01"
  parent_id = azapi_resource.firewall_policy[each.key].id
  name      = "rcg-${local.root_id}-common"

  body = {
    properties = {
      # 払い出しごとのルール（優先度 20000）より先に評価する。どれも許可のルールなので、順番で結果は変わらない。
      priority        = 200
      ruleCollections = module.common_firewall_rules[each.key].rule_collections
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_policy_busy) }

  # ポリシーを作り直すときは、新しいポリシーに先に作る（ファイアウォールが切り替わった時点で、共通ルールが効いている）。
  lifecycle {
    create_before_destroy = true
  }
}

resource "azapi_resource" "firewall" {
  for_each = local.hub_regions.firewall

  type      = "Microsoft.Network/azureFirewalls@2026-03-01"
  parent_id = azapi_resource.network_group[each.key].id
  name      = basename(local.regions[each.key].firewall_id)
  location  = each.key
  tags      = local.tags

  # ゾーンは書かない。ゾーンのあるリージョンでは、Azure が使えるゾーンを選んで、ゾーン冗長に置く（Microsoft の文書）。
  # ゾーンを書くと、容量の制限のあるリージョンで作れない（Japan East で 1〜3 を書いて拒否された。2026-12-20）。
  body = {
    properties = {
      sku            = { name = "AZFW_VNet", tier = local.toggles.firewall_sku }
      firewallPolicy = { id = azapi_resource.firewall_policy[each.key].id }
      ipConfigurations = [{
        name = "default"
        properties = {
          subnet          = { id = azapi_resource.hub_subnet["${each.key}/AzureFirewallSubnet"].id }
          publicIPAddress = { id = azapi_resource.public_ip["${each.key}/afw"].id }
        }
      }]
      # 管理用の NIC。強制トンネリング（既定の経路をオンプレミスへ向ける）と、管理の通信を分けるのに要る。
      # 作るときにしか有効にできない。
      managementIpConfiguration = {
        name = "management"
        properties = {
          subnet          = { id = azapi_resource.hub_subnet["${each.key}/AzureFirewallManagementSubnet"].id }
          publicIPAddress = { id = azapi_resource.public_ip["${each.key}/afw-mgmt"].id }
        }
      }
    }
  }

  response_export_values = ["properties.ipConfigurations"]

  # 2 つの一覧は、同じコードを含む。azapi は、同じ値が 2 つあると断るので、重なりを除く。
  retry = { error_message_regex = distinct(concat(module.config.retry.transport, local.retry_policy_busy, local.retry_vnet_busy)) }

  lifecycle {
    # 作った直後は、Azure が IP をまだ返さないことがある（実環境で確かめた）。そのときは、次の plan で確かめる。
    # 実環境テスト（tests/spec/test_connectivity.py）も、同じ位置にあることを確かめる。
    postcondition {
      condition     = try(self.output.properties.ipConfigurations[0].properties.privateIPAddress, local.firewall_private_ip[each.key]) == local.firewall_private_ip[each.key]
      error_message = "ファイアウォールのプライベート IP が、AzureFirewallSubnet の ${module.config.hub_network.firewall_host} 番目のアドレスではありません。払い出しのスタックは、この位置を前提にしています。"
    }
  }

  timeouts {
    create = "90m"
    update = "90m"
    delete = "90m"
  }

  depends_on = [azapi_resource.resolver_inbound, azapi_resource.resolver_outbound, azapi_resource.common_firewall_rules]
}

# --- ゲートウェイ -----------------------------------------------------------------

locals {
  # ゾーンのないリージョンでは、ゾーン冗長でない SKU にする。
  gateways = merge(
    local.toggles.expressroute_gateway ? {
      for region in keys(local.short) : "${region}/er" => {
        region = region
        name   = "vgw-${local.root_id}-er-${local.short[region]}"
        properties = {
          gatewayType = "ExpressRoute"
          sku         = { for key in ["name", "tier"] : key => length(local.availability_zones[region]) > 0 ? "ErGw1AZ" : "Standard" }
        }
      }
    } : {},
    local.toggles.vpn_gateway ? {
      for region in keys(local.short) : "${region}/vpn" => {
        region = region
        name   = "vgw-${local.root_id}-vpn-${local.short[region]}"
        properties = {
          gatewayType          = "Vpn"
          vpnType              = "RouteBased"
          vpnGatewayGeneration = "Generation2"
          sku                  = { for key in ["name", "tier"] : key => length(local.availability_zones[region]) > 0 ? "VpnGw2AZ" : "VpnGw2" }
          activeActive         = false
          enableBgp            = true
        }
      }
    } : {},
  )
}

# 接続（オンプレミスの機器、ExpressRoute の回線）は、このスタックでは作らない。基盤管理者が作る（OPS-003）。
resource "azapi_resource" "gateway" {
  for_each = local.gateways

  type      = "Microsoft.Network/virtualNetworkGateways@2026-03-01"
  parent_id = azapi_resource.network_group[each.value.region].id
  name      = each.value.name
  location  = each.value.region
  tags      = local.tags

  body = {
    properties = merge(each.value.properties, {
      ipConfigurations = [{
        name = "default"
        properties = {
          privateIPAllocationMethod = "Dynamic"
          subnet                    = { id = azapi_resource.hub_subnet["${each.value.region}/GatewaySubnet"].id }
          publicIPAddress           = { id = azapi_resource.public_ip[each.key].id }
        }
      }]
    })
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_vnet_busy) }

  timeouts {
    create = "120m"
    update = "120m"
    delete = "120m"
  }

  depends_on = [azapi_resource.firewall]
}

# --- DNS Private Resolver ---------------------------------------------------------

resource "azapi_resource" "resolver" {
  for_each = local.hub_regions.resolver

  type      = "Microsoft.Network/dnsResolvers@2025-05-01"
  parent_id = azapi_resource.network_group[each.key].id
  name      = "dnspr-${local.root_id}-${each.value}"
  location  = each.key
  tags      = local.tags

  body = {
    properties = {
      virtualNetwork = { id = azapi_resource.hub[each.key].id }
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, module.config.retry.children, ["AnotherOperationInProgress"]) }

  depends_on = [azapi_resource.hub_subnet]
}

# 受け口。オンプレミスとファイアウォールの DNS プロキシが、ここへ問い合わせる。
resource "azapi_resource" "resolver_inbound" {
  for_each = local.hub_regions.resolver

  type      = "Microsoft.Network/dnsResolvers/inboundEndpoints@2025-05-01"
  parent_id = azapi_resource.resolver[each.key].id
  name      = "in"
  location  = each.key
  tags      = local.tags

  body = {
    properties = {
      ipConfigurations = [{
        privateIpAllocationMethod = "Dynamic"
        subnet                    = { id = azapi_resource.hub_subnet["${each.key}/snet-dns-in"].id }
      }]
    }
  }

  response_export_values = ["properties.ipConfigurations"]

  # ゲートウェイと並んで、ハブの VNet のサブネットを使う。VNet の操作が重なったら、やり直す。
  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_vnet_busy) }
}

# 送り口。転送ルールに当てはまる名前を、オンプレミスなどの DNS サーバーへ送る。
resource "azapi_resource" "resolver_outbound" {
  for_each = local.hub_regions.resolver

  type      = "Microsoft.Network/dnsResolvers/outboundEndpoints@2025-05-01"
  parent_id = azapi_resource.resolver[each.key].id
  name      = "out"
  location  = each.key
  tags      = local.tags

  body = {
    properties = {
      subnet = { id = azapi_resource.hub_subnet["${each.key}/snet-dns-out"].id }
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_vnet_busy) }

  depends_on = [azapi_resource.resolver_inbound]
}

resource "azapi_resource" "forwarding_ruleset" {
  for_each = local.hub_regions.resolver

  type      = "Microsoft.Network/dnsForwardingRulesets@2025-05-01"
  parent_id = azapi_resource.network_group[each.key].id
  name      = basename(local.regions[each.key].forwarding_ruleset_id)
  location  = each.key
  tags      = local.tags

  body = {
    properties = {
      dnsResolverOutboundEndpoints = [{ id = azapi_resource.resolver_outbound[each.key].id }]
    }
  }
}

resource "azapi_resource" "forwarding_rule" {
  for_each = merge([
    for region in keys(local.hub_regions.resolver) : {
      for rule in module.config.dns_forwarding_rules : "${region}/${rule.name}" => merge(rule, { region = region })
    }
  ]...)

  type      = "Microsoft.Network/dnsForwardingRulesets/forwardingRules@2025-05-01"
  parent_id = azapi_resource.forwarding_ruleset[each.value.region].id
  name      = each.value.name

  body = {
    properties = {
      # 名前は、末尾に . を付けて渡す。
      domainName          = "${each.value.domain}."
      targetDnsServers    = [for server in each.value.servers : { ipAddress = server, port = 53 }]
      forwardingRuleState = "Enabled"
    }
  }
}

# ハブの VNet にリンクする。受け口に来た問い合わせに、転送ルールが効く。
resource "azapi_resource" "forwarding_link" {
  for_each = local.hub_regions.resolver

  type      = "Microsoft.Network/dnsForwardingRulesets/virtualNetworkLinks@2025-05-01"
  parent_id = azapi_resource.forwarding_ruleset[each.key].id
  name      = "hub-${each.value}"

  body = {
    properties = {
      virtualNetwork = { id = azapi_resource.hub[each.key].id }
    }
  }

  # ファイアウォールの作成と並んで、ハブの VNet を使う。VNet の操作が重なったら、やり直す。
  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_vnet_busy) }
}

# --- Azure Bastion ----------------------------------------------------------------

resource "azapi_resource" "bastion" {
  for_each = local.hub_regions.bastion

  type      = "Microsoft.Network/bastionHosts@2026-03-01"
  parent_id = azapi_resource.network_group[each.key].id
  name      = "bas-${local.root_id}-${each.value}"
  location  = each.key
  tags      = local.tags

  body = {
    sku = { name = local.toggles.bastion_sku }
    properties = merge(
      {
        ipConfigurations = [{
          name = "default"
          properties = {
            subnet          = { id = azapi_resource.hub_subnet["${each.key}/AzureBastionSubnet"].id }
            publicIPAddress = { id = azapi_resource.public_ip["${each.key}/bas"].id }
          }
        }]
      },
      # 手元の SSH や RDP の道具から、Bastion 経由でつなげるようにする（Standard 以上）。
      local.toggles.bastion_sku == "Basic" ? {} : { enableTunneling = true },
    )
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_vnet_busy) }

  # SKU を上げるのは、その場の更新になる。作るのと同じくらいかかる。
  timeouts {
    create = "60m"
    update = "60m"
    delete = "60m"
  }

  depends_on = [azapi_resource.gateway]
}

# --- DDoS 保護 --------------------------------------------------------------------

# プランは 1 つで、すべてのリージョンの VNet を守る。VNet への関連付けは、ポリシー（Enable-DDoS-VNET と
# Enforce-GR-Network0）が行う。
resource "azapi_resource" "ddos_plan" {
  count = local.toggles.ddos_protection == "network" ? 1 : 0

  type      = "Microsoft.Network/ddosProtectionPlans@2026-03-01"
  parent_id = azapi_resource.network_group[local.location].id
  name      = basename(local.resources.ddos_protection_plan_id)
  location  = local.location
  tags      = local.tags

  body = {}

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready) }
}
