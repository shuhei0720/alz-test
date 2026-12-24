# ネットワークの管理（Azure Virtual Network Manager）。
#
# 管理する範囲は、本番の階層の全体。払い出したサブスクリプションの VNet も、ここから管理する。
# 管理グループを範囲にするには、その管理グループに Microsoft.Network が登録されている必要がある
# （種まきが登録する）。

locals {
  # 構成を反映するリージョン。
  target_locations = keys(local.regions)
  # 同じ親を持つプールを同時に作ると、片方が「前提条件に合わない」で断られる。待ってやり直す。
  retry_pool_busy = ["PreconditionFailed"]
  # 反映を外しても（uncommit）、外れ終わるまでの数十秒は、構成を消せない。消えるまで、待ってやり直す（実環境で起きた）。
  retry_undeploying = ["has been deployed"]

  # インターネットから受け付けないポート。NSG で許可しても、この拒否が先に効く。
  # 足すときは、ここに足す。優先度は、キーの名前の順に 100 から付ける（rdp、smb、ssh、winrm）。
  denied_from_internet = {
    ssh   = { protocol = "Tcp", ports = ["22"] }
    rdp   = { protocol = "Any", ports = ["3389"] }
    winrm = { protocol = "Tcp", ports = ["5985", "5986"] }
    smb   = { protocol = "Tcp", ports = ["445"] }
  }
}

resource "azapi_resource" "network_manager" {
  type      = "Microsoft.Network/networkManagers@2026-03-01"
  parent_id = azapi_resource.network_group[local.location].id
  name      = basename(local.resources.network_manager_id)
  location  = local.location
  tags      = local.tags

  body = {
    properties = {
      description                 = "ハブとスポークの接続、スポークの経路、組織共通の拒否ルール、アドレスのプール"
      networkManagerScopes        = { managementGroups = [local.root_group_id] }
      networkManagerScopeAccesses = ["Connectivity", "Routing", "SecurityAdmin"]
    }
  }

  # 消すとき、プールの削除が裏で終わるまでは「子が残っている」と断られる。待ってやり直す。
  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready, ["CannotDeleteResource"]) }
}

# --- アドレスのプール -----------------------------------------------------------
#
# 全体 → リージョン → 用途（基盤用、払い出し用）の 3 段。範囲は config/settings.yaml の
# regions.<名前>.address_space から決まる（modules/config）。

resource "azapi_resource" "root_pool" {
  type      = "Microsoft.Network/networkManagers/ipamPools@2026-03-01"
  parent_id = azapi_resource.network_manager.id
  name      = basename(local.resources.ipam_root_pool_id)
  location  = local.location
  tags      = local.tags

  body = {
    properties = {
      description     = "基盤が管理するアドレスの全体"
      addressPrefixes = [for region in local.regions : region.ipam_pools.region.address_prefix]
    }
  }
}

resource "azapi_resource" "region_pool" {
  for_each = local.regions

  type      = "Microsoft.Network/networkManagers/ipamPools@2026-03-01"
  parent_id = azapi_resource.network_manager.id
  name      = basename(each.value.ipam_pools.region.id)
  location  = local.location
  tags      = local.tags

  body = {
    properties = {
      description     = "${each.key} のアドレス"
      parentPoolName  = azapi_resource.root_pool.name
      addressPrefixes = [each.value.ipam_pools.region.address_prefix]
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_pool_busy) }
}

resource "azapi_resource" "purpose_pool" {
  for_each = merge([
    for name, region in local.regions : {
      for purpose in ["platform", "landingzones"] :
      "${name}/${purpose}" => merge(region.ipam_pools[purpose], { region = name, purpose = purpose })
    }
  ]...)

  type      = "Microsoft.Network/networkManagers/ipamPools@2026-03-01"
  parent_id = azapi_resource.network_manager.id
  name      = basename(each.value.id)
  location  = local.location
  tags      = local.tags

  body = {
    properties = {
      description     = each.value.purpose == "platform" ? "${each.value.region} の基盤用（ハブなど）" : "${each.value.region} の払い出し用（スポーク）"
      parentPoolName  = azapi_resource.region_pool[each.value.region].name
      addressPrefixes = [each.value.address_prefix]
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_pool_busy) }
}

# --- アドレスの予約 -------------------------------------------------------------
#
# Azure の外（事業所など）で使っている範囲を、VNet に割り当てないように、プールに予約する
# （config/settings.yaml の reservations。ポータルの申請で足す、外す）。入れるプールは、範囲から決まる（modules/config）。

resource "azapi_resource" "reservation" {
  for_each = local.resources.reservations

  type      = "Microsoft.Network/networkManagers/ipamPools/staticCidrs@2026-03-01"
  parent_id = each.value.pool_id
  name      = each.key

  body = {
    properties = {
      description     = each.value.description
      addressPrefixes = [each.value.address_prefix]
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_pool_busy) }

  # プールは、命名規則から組み立てた ID で指す。作る順と消す順を、ここで決める。
  depends_on = [azapi_resource.region_pool, azapi_resource.purpose_pool]
}

# --- スポークを入れるグループ ---------------------------------------------------
#
# 払い出しが、作った VNet をここに入れる（corp か online）。入れた VNet には、反映済みの構成が自動で効く。

resource "azapi_resource" "spoke_group" {
  for_each = merge([
    for name, region in local.regions : {
      for group, id in region.network_group_ids :
      "${name}/${group}" => { id = id, region = name, group = group }
    }
  ]...)

  type      = "Microsoft.Network/networkManagers/networkGroups@2026-03-01"
  parent_id = azapi_resource.network_manager.id
  name      = basename(each.value.id)

  body = {
    properties = {
      description = "${each.value.region} の ${each.value.group} のスポーク"
      memberType  = "VirtualNetwork"
    }
  }
}

# --- ハブとスポークの接続 -------------------------------------------------------

# リージョンごとに、corp のスポークをそのリージョンのハブにつなぐ。スポークどうしは、直接はつながない。
resource "azapi_resource" "hub_and_spoke" {
  for_each = local.regions

  type      = "Microsoft.Network/networkManagers/connectivityConfigurations@2026-03-01"
  parent_id = azapi_resource.network_manager.id
  name      = "cc-${local.root_id}-hub-and-spoke-${module.config.regions[each.key].short_name}"

  body = {
    properties = {
      description          = "${each.key} の corp のスポークを、ハブにつなぐ"
      connectivityTopology = "HubAndSpoke"
      hubs = [{
        resourceId   = azapi_resource.hub[each.key].id
        resourceType = "Microsoft.Network/virtualNetworks"
      }]
      appliesToGroups = [{
        networkGroupId    = azapi_resource.spoke_group["${each.key}/corp"].id
        groupConnectivity = "None"
        # ハブにゲートウェイがあれば、スポークから使わせる。
        useHubGateway = local.gateway ? "True" : "False"
        isGlobal      = "False"
      }]
      isGlobal              = "False"
      deleteExistingPeering = "True"
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_undeploying) }
}

# --- 組織共通の拒否ルール -------------------------------------------------------

resource "azapi_resource" "security_admin" {
  type      = "Microsoft.Network/networkManagers/securityAdminConfigurations@2026-03-01"
  parent_id = azapi_resource.network_manager.id
  name      = "sac-${local.root_id}"

  body = {
    properties = {
      description = "すべてのスポークに掛ける、組織共通のルール"
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_undeploying) }
}

resource "azapi_resource" "baseline_rules" {
  type      = "Microsoft.Network/networkManagers/securityAdminConfigurations/ruleCollections@2026-03-01"
  parent_id = azapi_resource.security_admin.id
  name      = "rc-${local.root_id}-baseline"

  body = {
    properties = {
      description     = "インターネットからの管理用ポートへの接続を拒否する"
      appliesToGroups = [for key in sort(keys(azapi_resource.spoke_group)) : { networkGroupId = azapi_resource.spoke_group[key].id }]
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_undeploying) }
}

resource "azapi_resource" "deny_from_internet" {
  for_each = local.denied_from_internet

  type      = "Microsoft.Network/networkManagers/securityAdminConfigurations/ruleCollections/rules@2026-03-01"
  parent_id = azapi_resource.baseline_rules.id
  name      = "deny-${each.key}-from-internet"

  body = {
    kind = "Custom"
    properties = {
      description           = "インターネットから ${each.key} への接続を拒否する"
      access                = "Deny"
      direction             = "Inbound"
      priority              = 100 + index(keys(local.denied_from_internet), each.key)
      protocol              = each.value.protocol
      sources               = [{ addressPrefixType = "ServiceTag", addressPrefix = "Internet" }]
      destinations          = [{ addressPrefixType = "IPPrefix", addressPrefix = "*" }]
      sourcePortRanges      = ["0-65535"]
      destinationPortRanges = each.value.ports
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_undeploying) }
}

# --- スポークの経路（ファイアウォールがあるとき） ---------------------------------
#
# corp のスポークの既定の経路（0.0.0.0/0）を、そのリージョンのファイアウォールに向ける。
# - スポークのサブネットにある経路表に、AVNM が経路を書き足す（UseExisting）。ガードレール（Enforce-GR-Network0）が、
#   プロファイルによらず、経路表のないサブネットの作成を拒否するので、払い出しは、払い出すサブネットにいつも
#   経路表を付ける
# - ゲートウェイが学んだ経路は、スポークに伝えない。オンプレミスへの通信も、ファイアウォールを通す
# - 同じ宛先の経路を利用者が先に書いていると、AVNM の経路は足されない（Azure の決まり）。
#   実環境テストが、スポークの経路を確かめる

resource "azapi_resource" "routing" {
  count = local.toggles.firewall ? 1 : 0

  type      = "Microsoft.Network/networkManagers/routingConfigurations@2026-03-01"
  parent_id = azapi_resource.network_manager.id
  name      = "rtc-${local.root_id}"

  body = {
    properties = {
      description         = "corp のスポークの通信を、ファイアウォールに通す"
      routeTableUsageMode = "UseExisting"
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_undeploying) }
}

resource "azapi_resource" "routing_rules" {
  for_each = local.toggles.firewall ? local.regions : {}

  type      = "Microsoft.Network/networkManagers/routingConfigurations/ruleCollections@2026-03-01"
  parent_id = azapi_resource.routing[0].id
  name      = "rc-${local.root_id}-to-firewall-${module.config.regions[each.key].short_name}"

  body = {
    properties = {
      description                = "${each.key} の corp のスポーク"
      appliesTo                  = [{ networkGroupId = azapi_resource.spoke_group["${each.key}/corp"].id }]
      disableBgpRoutePropagation = "True"
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_undeploying) }
}

resource "azapi_resource" "default_to_firewall" {
  for_each = local.toggles.firewall ? local.regions : {}

  type      = "Microsoft.Network/networkManagers/routingConfigurations/ruleCollections/rules@2026-03-01"
  parent_id = azapi_resource.routing_rules[each.key].id
  name      = "default-to-firewall"

  body = {
    properties = {
      description = "既定の経路を、${each.key} のファイアウォールへ"
      destination = { type = "AddressPrefix", destinationAddress = "0.0.0.0/0" }
      nextHop     = { nextHopType = "VirtualAppliance", nextHopAddress = local.firewall_private_ip[each.key] }
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_undeploying) }
}

# --- 構成の反映 -----------------------------------------------------------------
#
# 構成は、作っただけでは効かない。リージョンに反映して、はじめて効く。
# 反映は「このリージョンで効かせる構成の一覧」を渡す操作で、渡した一覧がそのまま目標の状態になる。
# 構成を変えたときは、反映をやり直す。削除するときは、先に空の一覧を反映して外す。

locals {
  commits = {
    Connectivity = {
      ids = [for name in sort(keys(local.regions)) : azapi_resource.hub_and_spoke[name].id]
    }
    SecurityAdmin = {
      ids = [azapi_resource.security_admin.id]
    }
  }
  # スポークの経路は、ファイアウォールがあるときだけ反映する。外すときは、空の一覧を反映する（uncommit）。
  routing_commits = local.toggles.firewall ? {
    Routing = {
      ids = [azapi_resource.routing[0].id]
    }
  } : {}
}

resource "azapi_resource_action" "commit" {
  for_each = local.commits

  type        = "Microsoft.Network/networkManagers@2026-03-01"
  resource_id = azapi_resource.network_manager.id
  action      = "commit"
  method      = "POST"

  body = {
    commitType       = each.key
    configurationIds = each.value.ids
    targetLocations  = local.target_locations
  }

  lifecycle {
    replace_triggered_by = [
      azapi_resource.hub_and_spoke,
      azapi_resource.baseline_rules,
      azapi_resource.deny_from_internet,
    ]
  }

  # ハブのゲートウェイを使わせる接続構成は、ゲートウェイができてから反映する。
  depends_on = [azapi_resource.gateway]
}

# スポークの経路の反映。ファイアウォールがないときは、ルールが 1 つもないので、反映も置かない
# （replace_triggered_by は、ないリソースを参照できない）。
resource "azapi_resource_action" "routing_commit" {
  for_each = local.routing_commits

  type        = "Microsoft.Network/networkManagers@2026-03-01"
  resource_id = azapi_resource.network_manager.id
  action      = "commit"
  method      = "POST"

  body = {
    commitType       = each.key
    configurationIds = each.value.ids
    targetLocations  = local.target_locations
  }

  lifecycle {
    replace_triggered_by = [
      azapi_resource.routing_rules,
      azapi_resource.default_to_firewall,
    ]
  }

  depends_on = [azapi_resource.default_to_firewall]
}

resource "azapi_resource_action" "uncommit" {
  for_each = merge(local.commits, local.routing_commits)

  type        = "Microsoft.Network/networkManagers@2026-03-01"
  resource_id = azapi_resource.network_manager.id
  action      = "commit"
  method      = "POST"
  when        = "destroy"

  body = {
    commitType       = each.key
    configurationIds = []
    targetLocations  = local.target_locations
  }

  # 削除は依存の逆順になる。構成より先に、反映を外す。
  depends_on = [
    azapi_resource.hub_and_spoke,
    azapi_resource.deny_from_internet,
    azapi_resource.default_to_firewall,
  ]
}
