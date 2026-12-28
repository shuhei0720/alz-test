# 払い出す VNet。リージョンごとに 1 つ。
#
# - アドレスは、払い出し用のプール（AVNM の IPAM）から、大きさを指定して割り当てる。サブネットも、同じプールから
#   大きさだけを指定し、範囲は Azure が VNet の中の空きから選ぶ
# - 大きさは、申請で広げられる（狭められない）。広げると、Azure は同じ場所で広げるか、離れた範囲を足す
#   （実環境で確認）。DNS サーバーと大きさは、基盤が持ち続ける（azapi_update_resource.network）
# - DNS サーバーは、どの VNet も基盤が書く。corp でファイアウォールがあれば、その DNS プロキシ。ほかは Azure の既定
#   （corp から online に移した VNet が、届かないファイアウォールを向いたまま残らないように）
# - corp と online の VNet は、それぞれのネットワークグループに入れる。
#   corp は AVNM がハブにつなぐ。組織共通の拒否ルールは、どちらにも掛かる
# - ファイアウォールの DNS プロキシがない構成では、corp の VNet を Private DNS ゾーンに直接リンクする
# - AI ワークロード用の VNet（ai）は、エージェントと MCP サーバー用のサブネットを先に作り、DNS は Azure の既定のまま、
#   ゾーンに直接リンクする。DNS Private Resolver があれば、転送ルールセットにもリンクする（docs/adr/ADR-0045）
# - ファイアウォールがある構成の部品（経路表、DNS、GatewaySubnet の経路、ルール）は firewall.tf
#
# VNet の中（サブネットの追加など）は、利用者が自分で変えてよい。作ったあとの VNet 本体は、差分の対象にしない。
# タグは、基盤が持ち続ける（azapi_update_resource.tags）。

locals {
  networks = {
    for region, network in try(local.definition.networks, {}) : region => {
      short = module.config.regions[region].short_name
      size  = network.size
      ai    = try(network.ai, false)
      # AI ワークロード用の VNet には、基盤が AI 用のサブネットも作る（範囲は IPAM が選ぶので、順番は関係ない）。
      subnets = concat(
        try(network.ai, false) ? module.config.ai_network.subnets : [],
        [for subnet in try(network.subnets, []) : { name = subnet.name, size = subnet.size, delegation = null }],
      )
      pool_id = local.resources.network_regions[region].ipam_pools.landingzones.id
      # sandbox は、どのグループにも入れない。
      group_id = try(local.resources.network_regions[region].network_group_ids[local.definition.management_group], null)
    }
  }

  # 基盤が作るサブネット。範囲は、Azure が IPAM の割り当てとして、VNet の中の空きから選ぶ（順番は関係ない）。
  subnets = merge([
    for region, network in local.networks : {
      for subnet in network.subnets : "${region}/${subnet.name}" => {
        region     = region
        name       = subnet.name
        size       = subnet.size
        delegation = subnet.delegation
        pool_id    = network.pool_id
      }
    }
  ]...)

  # ファイアウォールがないとき、corp のスポークは、ゾーンに直接リンクして名前を解決する。
  # ゾーンにない名前は、インターネットの DNS に問い合わせる（フォールバック）。
  # AI ワークロード用の VNet は、ファイアウォールがあっても DNS を Azure の既定のままにするので、同じくリンクする。
  dns_links = merge([
    for region, network in local.networks : {
      for zone in module.config.private_dns_zone_names : "${region}/${zone}" => {
        region = region
        zone   = zone
      }
    } if local.corp && (!local.toggles.firewall || network.ai)
  ]...)

  # 転送ルールセット（オンプレミスなどの名前）にリンクする、AI ワークロード用の VNet。
  forwarded_networks = {
    for region, network in local.networks : region => network
    if local.corp && network.ai && local.toggles.dns_private_resolver
  }
}

resource "azapi_resource" "network_group" {
  for_each = local.networks

  type      = "Microsoft.Resources/resourceGroups@2025-04-01"
  parent_id = local.subscription
  name      = "rg-${var.name}-network-${each.value.short}"
  location  = each.key
  tags      = local.tags

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready) }

  depends_on = [azapi_resource_action.provider]
}

resource "azapi_resource" "network" {
  for_each = local.networks

  type      = "Microsoft.Network/virtualNetworks@2026-03-01"
  parent_id = azapi_resource.network_group[each.key].id
  name      = "vnet-${var.name}-${each.value.short}"
  location  = each.key
  tags      = local.tags

  body = {
    properties = {
      addressSpace = {
        ipamPoolPrefixAllocations = [{
          numberOfIpAddresses = tostring(pow(2, 32 - each.value.size))
          pool                = { id = each.value.pool_id }
        }]
      }
    }
  }

  # 使うのは、下の更新の結果（広げた後の範囲）。この設定を外すと、VNet 本体の更新（PUT）になるので残す。
  response_export_values = ["properties.addressSpace.addressPrefixes"]

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready, local.retry_network_busy) }

  # 作ったあとは、利用者が変えてよい（サブネットなど）。大きさと DNS サーバーは、下の更新が持つ。
  # タグも、ここでは書き直さない（書き直すと本体の PUT になり、利用者のサブネットが消える）。下の tags が持つ。
  lifecycle {
    ignore_changes = [body, tags]
  }
}

# VNet 本体のうち、作った後も基盤が持ち続けるもの: 大きさ（IPAM の割り当ての個数）と、DNS サーバー。
#
# この更新は、いまの VNet を読んで書き戻す（PUT）。読み取り専用の割り当て済みの範囲
# （allocatedAddressPrefixes）は書き戻されず、範囲（addressPrefixes）だけが残るので、
# 「範囲は IPAM の割り当てから」のポリシー（Deny-VNet-Without-Ipam）に拒否される。
# 作るときと同じく範囲を空で送ると、Azure は IPAM の割り当てから範囲を保つ（実環境で確認）。
# sensitive_body は送るだけで読み戻さないので、毎回の差分にもならない。
resource "azapi_update_resource" "network" {
  for_each = local.networks

  type        = "Microsoft.Network/virtualNetworks@2026-03-01"
  resource_id = azapi_resource.network[each.key].id

  body = {
    properties = merge(
      {
        addressSpace = {
          ipamPoolPrefixAllocations = [{
            numberOfIpAddresses = tostring(pow(2, 32 - each.value.size))
            pool                = { id = each.value.pool_id }
          }]
        }
      },
      # DNS は、corp でファイアウォールがあれば、そのリージョンのファイアウォールの DNS プロキシ（firewall.tf）。
      # ほか（online、sandbox、AI ワークロード用、ファイアウォールのない構成）は空。空にすると、Azure の既定の DNS に戻る
      # （Azure は、空の一覧をそのまま返す。実環境で確認）。online にも書くのは、corp から online に移した VNet が、
      # つながらなくなったファイアウォールを向いたまま残らないようにするため。
      # 基盤を削除しているあいだは、ハブを読めないので空になる（firewall.tf の firewall_networks。その plan は見るだけ）。
      {
        dhcpOptions = { dnsServers = contains(keys(local.firewall_networks), each.key) && !each.value.ai ? [local.firewall_ip[each.key]] : [] }
      },
    )
  }

  sensitive_body = {
    properties = {
      addressSpace = { addressPrefixes = [] }
    }
  }

  # 広げた後の範囲（離れた範囲を足すと、2 つ以上になる）。経路と IP グループが使う（firewall.tf）。
  response_export_values = ["properties.addressSpace.addressPrefixes"]

  # 同じ VNet への変更は、同時に 1 つだけ。
  locks = [azapi_resource.network[each.key].id]
  retry = { error_message_regex = concat(module.config.retry.transport, ["AnotherOperationInProgress"]) }
}

# 払い出したときの大きさ。広げた後の範囲を、この大きさの区切りに分けて、GatewaySubnet の経路にする（firewall.tf）。
# Azure は、広げた分を、この大きさにそろった範囲で足すか、同じ場所で広げる（実環境で確認）ので、範囲は必ず
# この区切りで分けられる。区切りの数は、定義の大きさだけで決まり、plan の時に分かる（広げる plan でも）。
resource "terraform_data" "network_unit" {
  for_each = local.networks

  input = each.value.size

  # 作った時の大きさのまま。広げても変えない（作り直したときだけ、新しい大きさになる）。
  lifecycle {
    ignore_changes = [input]
  }
}

# --- ハブとのピアリングの同期 -------------------------------------------------------
#
# corp の VNet とハブのピアリングは、AVNM（ハブ＆スポークの接続構成）が作る。AVNM は、VNet を広げても、
# ピアリングを同期しない（自動で同期するのは mesh だけ）。同期しないと、ハブ側のピアリングは広げる前の範囲のまま
# （LocalNotInSync）で、ハブ（ファイアウォール、ゲートウェイ、オンプレミス）から、広げた分に届かない（実環境で確認）。
# そこで、広げた VNet のハブ側のピアリングを、広げるたびに同期する（syncRemoteAddressSpace）。
#
# - 対象は、払い出したときより広げた corp の VNet だけ（network_unit と比べるので、plan の時に分かる）。
#   払い出したばかりの VNet は、AVNM がまだピアリングを作っていないことがあるので、対象にしない
# - ピアリングがまだないとき（広げた online の VNet を corp に移した直後など）は、飛ばす。AVNM がこれから作る
#   ピアリングは、広げた後の範囲で作られる。次の実行で見つかれば、そこで同期する（同期しても変わらない）。
#   実機検査が、ハブ側のピアリングが同期していることを確かめる（tests/spec/test_landing_zones.py）
# - ピアリングの名前は AVNM が決める。ハブの VNet のピアリングから、相手がこの VNet のものを探す
# - 同期は、ピアリングを読んで、そのまま書き戻す（PUT）だけ。設定は変わらない（実環境で確認）

locals {
  # 基盤を削除しているあいだは、ハブがないので、読まない（var.platform_deployed）。
  grown_networks = var.platform_deployed && local.corp ? {
    for region, network in local.networks : region => network
    if network.size < terraform_data.network_unit[region].input
  } : {}

  hub_peering_ids = {
    for region, list in data.azapi_resource_list.hub_peerings : region => one([
      for peering in list.output.peerings : peering.id
      if lower(peering.remote) == lower(azapi_resource.network[region].id)
    ])
  }
  # ピアリングが見つかった VNet だけを同期する。
  synced_networks = {
    for region, network in local.grown_networks : region => network
    if local.hub_peering_ids[region] != null
  }
}

data "azapi_resource_list" "hub_peerings" {
  for_each = local.grown_networks

  type                   = "Microsoft.Network/virtualNetworks/virtualNetworkPeerings@2026-03-01"
  parent_id              = local.resources.network_regions[each.key].hub_virtual_network_id
  response_export_values = { peerings = "value[].{id: id, remote: properties.remoteVirtualNetwork.id}" }
}

resource "azapi_update_resource" "hub_peering_sync" {
  for_each = local.synced_networks

  type        = "Microsoft.Network/virtualNetworks/virtualNetworkPeerings@2026-03-01"
  resource_id = local.hub_peering_ids[each.key]
  body        = {}

  update_query_parameters = { syncRemoteAddressSpace = ["true"] }

  # 広げるたびに、作り直して（もう一度書き戻して）同期する。
  replace_triggers_external_values = each.value.size

  # 権限（bootstrap の vending_network）を足した直後は、ロールの定義が行き渡るまで断られることがある。
  retry = { error_message_regex = concat(module.config.retry.transport, ["AnotherOperationInProgress", "AuthorizationFailed"]) }

  # 広げた後に同期する。
  depends_on = [azapi_update_resource.network]
}

# 基盤が作るサブネットに付ける、空のネットワークセキュリティグループ。ルールは利用者が足す。
# サブネットがなくても、VNet ごとに置く（無料）。基盤のサブネットの数で置くかを決めると、最後のサブネットを
# 消したときに、利用者が足したルールごと消える。利用者が自分で作るサブネットにも使える。
resource "azapi_resource" "security_group" {
  for_each = local.networks

  type      = "Microsoft.Network/networkSecurityGroups@2026-03-01"
  parent_id = azapi_resource.network_group[each.key].id
  name      = "nsg-${var.name}-${each.value.short}"
  location  = each.key
  tags      = local.tags

  body = {}

  # 作ったばかりのリソースグループが、まだ見えないことがある。VNet と同じように、待ってやり直す。
  # 消すときに、AVNM の後片付けと重なったときも、待ってやり直す。
  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready, local.retry_network_busy) }

  # ルールは利用者が足す。タグは下の tags が持つ（本体を書き直すと、ルールが消える）。
  lifecycle {
    ignore_changes = [body, tags]
  }
}

resource "azapi_resource" "subnet" {
  for_each = local.subnets

  type      = "Microsoft.Network/virtualNetworks/subnets@2026-03-01"
  parent_id = azapi_resource.network[each.value.region].id
  name      = each.value.name

  body = {
    properties = merge(
      {
        # 範囲は、VNet と同じプールから、大きさだけを指定して割り当てる（Azure が VNet の中の空きから選ぶ）。
        ipamPoolPrefixAllocations = [{
          numberOfIpAddresses = tostring(pow(2, 32 - each.value.size))
          pool                = { id = each.value.pool_id }
        }]
        # 既定の送信アクセス（暗黙の送信元 IP）を使わない。
        defaultOutboundAccess = false
        networkSecurityGroup  = { id = azapi_resource.security_group[each.value.region].id }
        routeTable            = { id = azapi_resource.route_table[each.value.region].id }
      },
      # AI ワークロード用のエージェントと MCP サーバーのサブネットは、Container Apps の環境に委任する。
      each.value.delegation == null ? {} : {
        delegations = [{ name = "delegation", properties = { serviceName = each.value.delegation } }]
      },
    )
  }

  # 同じ VNet への変更は、同時に 1 つだけ。locks が並べるのは、このスタックの操作だけなので、
  # AVNM の操作（ピアリング、経路）と重なったときは、待ってやり直す。
  # エージェントのサブネットは、使っていたもの（Foundry など）を消した後も、しばらく「使用中」のまま残る
  # （legionservicelink）。Azure が外すまで待つ。
  locks = [azapi_resource.network[each.value.region].id]
  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_network_busy, ["legionservicelink"]) }

  timeouts {
    delete = "90m"
  }

  # 作ったあとは、利用者が変えてよい（委任、サービスエンドポイントなど）。
  lifecycle {
    ignore_changes = [body]
  }

  # VNet を広げてから作る。広げた分に入るサブネットを先に作ると、IPAM が空きがないとして拒否する
  # （CannotCompletePrefixAssignmentForSubnet。実環境で確認）。
  depends_on = [azapi_update_resource.network]
}

# --- 経路表 -----------------------------------------------------------------------
#
# 経路表は、プロファイルによらず作り、基盤のサブネットに付ける（経路表は無料）。
# - ファイアウォールがある構成では、AVNM のルーティング構成が、既定の経路（0.0.0.0/0 → ファイアウォール）を書き足す（corp）。
#   ガードレールが、経路表のないサブネットの作成を拒否する（DES-005 8.1）
# - プロファイルを切り替えても、サブネットの経路表は変わらない。production だけで作ると、free に戻すときに、
#   サブネットが使っている経路表を消せず（InUseRouteTableCannotBeDeleted）、apply が止まる。また、free で作った
#   サブネットには経路表がなく、production に切り替えると、AVNM が自分の経路表を作って付け、基盤の経路表が使われない
#   （実環境で確かめた）

resource "azapi_resource" "route_table" {
  for_each = local.networks

  type      = "Microsoft.Network/routeTables@2026-03-01"
  parent_id = azapi_resource.network_group[each.key].id
  name      = "rt-${var.name}-${each.value.short}"
  location  = each.key
  tags      = local.tags

  body = {
    properties = {
      # ゲートウェイが学んだ経路は伝えない。オンプレミスへの通信も、ファイアウォールを通す。
      disableBgpRoutePropagation = true
    }
  }

  # 作ったばかりのリソースグループが、まだ見えないことがある。VNet と同じように、待ってやり直す。
  # 消すときに、AVNM の後片付けと重なったときも、待ってやり直す。
  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready, local.retry_network_busy) }

  # 経路は、AVNM が書き足す。利用者が足してもよい（宛先が 0.0.0.0/0 の経路は書かない。DES-006）。
  # ここで本体を書き直すと、経路が消える。タグは下の tags が持つ。
  lifecycle {
    ignore_changes = [body, tags]
  }
}

# 基盤のサブネットの経路表は、作った後も基盤が持つ（サブネットのほかの設定は、利用者が変えてよい）。
# 経路表を付ける前に作ったサブネットにも、ここで付ける（AVNM が付けた経路表から、付け替える）。
resource "azapi_update_resource" "subnet_route_table" {
  for_each = local.subnets

  type        = "Microsoft.Network/virtualNetworks/subnets@2026-03-01"
  resource_id = azapi_resource.subnet[each.key].id

  body = {
    properties = {
      routeTable = { id = azapi_resource.route_table[each.value.region].id }
    }
  }

  # 同じ VNet への変更は、同時に 1 つだけ。
  locks = [azapi_resource.network[each.value.region].id]
  retry = { error_message_regex = concat(module.config.retry.transport, ["AnotherOperationInProgress"]) }
}

# --- タグ -------------------------------------------------------------------------
#
# VNet、NSG、経路表は、作った後の本体を利用者に任せる（ignore_changes）。そのため、設定のタグを変えても、
# 本体には届かない。タグだけを書く API（Microsoft.Resources/tags）で、基盤のタグを書き続ける。
# - 本体は書き直さない（書き直すと、利用者のサブネットとルール、AVNM が足した経路が消える）
# - 今あるタグに、基盤のタグを重ねて書く（Azure が返したタグに、設定のタグを重ねて書き戻す）。利用者が足したタグは残る。
#   基盤のタグの値を利用者が変えると、次の実行で戻す。設定からタグの名前を消しても、ここでは消えない
locals {
  tagged = merge([
    for region in keys(local.networks) : {
      "${region}/network"        = { region = region, id = azapi_resource.network[region].id }
      "${region}/security-group" = { region = region, id = azapi_resource.security_group[region].id }
      "${region}/route-table"    = { region = region, id = azapi_resource.route_table[region].id }
    }
  ]...)
}

resource "azapi_update_resource" "tags" {
  for_each = local.tagged

  type        = "Microsoft.Resources/tags@2024-03-01"
  resource_id = "${each.value.id}/providers/Microsoft.Resources/tags/default"

  body = {
    properties = { tags = local.tags }
  }

  # VNet への変更は、同時に 1 つだけ（NSG と経路表も、VNet のサブネットの変更と重なると待たされる）。
  locks = [azapi_resource.network[each.value.region].id]
  retry = { error_message_regex = concat(module.config.retry.transport, ["AnotherOperationInProgress"]) }
}

# ネットワークグループに入れる。入れると、AVNM が 1〜2 分でハブとのピアリングを張る（corp）。
resource "azapi_resource" "member" {
  for_each = { for region, network in local.networks : region => network if network.group_id != null }

  type      = "Microsoft.Network/networkManagers/networkGroups/staticMembers@2026-03-01"
  parent_id = each.value.group_id
  name      = "${var.name}-${each.value.short}"

  body = {
    properties = {
      resourceId = azapi_resource.network[each.key].id
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_network_busy) }

  # VNet の中を作り終えてから入れる。サブネットの作成と同時に入れると、AVNM が VNet を変更できず、
  # 所属が失敗の状態になる（実環境で確認）。
  depends_on = [azapi_resource.subnet, azapi_update_resource.subnet_route_table, azapi_resource.dns_link, azapi_update_resource.network, azapi_resource.forwarding_link]
}

resource "azapi_resource" "dns_link" {
  for_each = local.dns_links

  type      = "Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01"
  parent_id = "${local.resources.dns_resource_group_id}/providers/Microsoft.Network/privateDnsZones/${each.value.zone}"
  name      = "${var.name}-${local.networks[each.value.region].short}"
  location  = "global"
  tags      = local.tags

  body = {
    properties = {
      registrationEnabled = false
      resolutionPolicy    = "NxDomainRedirect"
      virtualNetwork      = { id = azapi_resource.network[each.value.region].id }
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_network_busy) }
}

# AI ワークロード用の VNet を、そのリージョンの DNS Private Resolver の転送ルールセットにリンクする。
# エージェントは VNet の DNS 設定を使い、10.0.0.0/8 の DNS サーバー（ファイアウォールの DNS プロキシ）には
# 届かないことがある（Microsoft の文書）。そこで DNS は Azure の既定のままにし、オンプレミスなどの名前は、
# ハブと同じ転送ルールで引けるようにする。ルールセットは、接続用サブスクリプションにある（vending_network のロールで作る）。
resource "azapi_resource" "forwarding_link" {
  for_each = local.forwarded_networks

  type      = "Microsoft.Network/dnsForwardingRulesets/virtualNetworkLinks@2025-05-01"
  parent_id = local.resources.network_regions[each.key].forwarding_ruleset_id
  name      = "${var.name}-${each.value.short}"

  body = {
    properties = {
      virtualNetwork = { id = azapi_resource.network[each.key].id }
    }
  }

  # ルールセットは、払い出しの全部で 1 つ。ほかの払い出しや接続のスタックが、同時に変えていることがある。
  # VNet も、サブネットの経路表などを変えている途中のことがある。待ってやり直す。
  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_network_busy) }

  depends_on = [azapi_resource.subnet]
}
