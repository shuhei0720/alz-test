# ファイアウォールのルール（schemas/firewall-rules.schema.json の形）を、Azure Firewall のポリシーの
# ルールのまとまり（ruleCollectionGroups の ruleCollections）に直す。
#
# 共通ルール（接続のスタック）と、払い出しごとのルール（払い出しのスタック）が、同じ直し方を使う。
# 書ける項目の組み合わせは、設定の検証（alzkit validate）が先に確かめている。
#
# - network のルールを先に評価する（Azure Firewall の決まり）。まとまりの中の優先度も、その順にする
# - 送信元を書いていないルールは、呼び出し側が渡す既定の送信元（sources）を使う
# - 払い出しの inbound のルールは、宛先を、その払い出しの IP グループ（inbound_destination）にする

variable "rules" {
  description = "ルールの一覧（config/settings.yaml の firewall_rules か、払い出しの定義の firewall_rules）。"
  type        = any
}

variable "sources" {
  description = "送信元を書いていないルールの送信元。addresses（CIDR）か ip_groups（IP グループの ID）。"
  type = object({
    addresses = optional(list(string), [])
    ip_groups = optional(list(string), [])
  })
}

variable "inbound_destination" {
  description = "inbound のルールの宛先にする IP グループの ID（払い出しのルールだけ）。"
  type        = string
  default     = null
}

locals {
  # application のルールで、ポートを書いていないときの既定。
  default_ports = { Https = "443", Http = "80" }

  network = [
    for rule in var.rules : merge(
      {
        ruleType    = "NetworkRule"
        name        = rule.name
        description = rule.description
        ipProtocols = rule.protocols
        # 宛先のポートは、どのプロトコルでも書く（ICMP は *）。
        destinationPorts = rule.ports
      },
      try(rule.direction, "outbound") == "inbound" ? {
        sourceAddresses     = rule.sources
        destinationIpGroups = [var.inbound_destination]
        } : merge(
        can(rule.sources) ? { sourceAddresses = rule.sources } : {
          sourceAddresses                     = var.sources.addresses
          sourceIpGroups                      = var.sources.ip_groups
        },
        can(rule.addresses) ? { destinationAddresses = rule.addresses } : {},
        can(rule.fqdns) ? { destinationFqdns = rule.fqdns } : {},
      ),
    )
    if rule.type == "network"
  ]

  application = [
    for rule in var.rules : merge(
      {
        ruleType    = "ApplicationRule"
        name        = rule.name
        description = rule.description
        protocols = flatten([
          for protocol in try(rule.protocols, ["Https"]) : [
            for port in try(rule.ports, [local.default_ports[protocol]]) : {
              protocolType = protocol
              port         = tonumber(port)
            }
          ]
        ])
      },
      can(rule.sources) ? { sourceAddresses = rule.sources } : {
        sourceAddresses                     = var.sources.addresses
        sourceIpGroups                      = var.sources.ip_groups
      },
      can(rule.fqdns) ? { targetFqdns = rule.fqdns } : {},
      can(rule.fqdn_tags) ? { fqdnTags = rule.fqdn_tags } : {},
    )
    if rule.type == "application"
  ]
}

output "rule_collections" {
  description = "ruleCollectionGroups の properties.ruleCollections に入れる値。ルールのない種類は含めない。"
  value = concat(
    length(local.network) == 0 ? [] : [{
      ruleCollectionType = "FirewallPolicyFilterRuleCollection"
      name               = "allow-network"
      priority           = 100
      action             = { type = "Allow" }
      rules              = local.network
    }],
    length(local.application) == 0 ? [] : [{
      ruleCollectionType = "FirewallPolicyFilterRuleCollection"
      name               = "allow-application"
      priority           = 200
      action             = { type = "Allow" }
      rules              = local.application
    }],
  )
}
