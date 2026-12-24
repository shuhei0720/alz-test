# ALZ ライブラリの割り当てに、この基盤の値を入れる。

locals {
  resources = module.config.platform_resources
  toggles   = module.config.toggles

  # このスタックより先にできているリソースグループ。修復用の ID に、この中のリソースを対象にした
  # ロールを割り当てる。config/stacks.yaml で、ポリシーより上にあるスタックが作るものだけを書く。
  resource_groups_ready = concat(
    [
      local.resources.logs_resource_group_id, # management
      local.resources.dns_resource_group_id,  # connectivity
    ],
    # ハブの VNet（connectivity）
    [for network in local.resources.network_regions : network.resource_group_id],
  )

  # ライブラリが「既定値」として受け取る値。参照先のリソースの ID は命名規則から組み立てるので、
  # リソースがまだなくても決まる（参照先のスタックが、同じ名前で作る）。
  default_values = {
    # ログの保存先と、仮想マシンの監視
    log_analytics_workspace_id                  = local.resources.log_analytics_workspace_id
    ama_user_assigned_managed_identity_id       = local.resources.monitor_agent_identity_id
    ama_user_assigned_managed_identity_name     = local.resources.monitor_agent_identity_name
    ama_vm_insights_data_collection_rule_id     = local.resources.data_collection_rule_ids.vminsights
    ama_change_tracking_data_collection_rule_id = local.resources.data_collection_rule_ids.changetracking
    # Private DNS ゾーン
    private_dns_zone_subscription_id     = module.config.subscriptions.connectivity
    private_dns_zone_resource_group_name = local.resources.dns_resource_group_name
    private_dns_zone_region              = local.location
    # DDoS 保護プラン
    ddos_protection_plan_id = local.resources.ddos_protection_plan_id
    # AMBA のアラート（切り替え項目 amba）。ルールを置くリソースグループは、各サブスクリプションに
    # Terraform が作るもの（modules/subscription-settings/amba.tf）と同じ名前、場所、タグにする。
    # ポリシーがグループを作り直しても、何も変わらない。ログ検索のアラートは、management スタックが
    # 作る ID を使う（ポリシーには作らせない）。
    amba_alz_management_subscription_id            = module.config.subscriptions.management
    amba_alz_resource_group_name                   = local.resources.subscription_settings.amba_resource_group_name
    amba_alz_resource_group_location               = local.location
    amba_alz_resource_group_tags                   = module.config.tags
    amba_alz_user_assigned_managed_identity_name   = local.resources.amba_identity_name
    amba_alz_byo_user_assigned_managed_identity_id = local.resources.amba_identity_id
  }
  policy_default_values = {
    for name, value in local.default_values : name => jsonencode({ value = value })
  }

  # 切り替え項目が無効のときに、割り当てないもの（config/policy.yaml の gated_assignments）。
  excluded_assignments = toset(module.config.excluded_policy_assignments)

  # ライブラリの割り当てが持つ仮の値のうち、使われないので落とすもの（割り当て名 => パラメーター名の正規表現）。
  unused_parameters = {
    # ゾーンごとの ID。ゾーンの置き場所（サブスクリプション、リソースグループ、リージョン）を
    # 渡しているので、ポリシーはそこから ID を組み立てる。ゾーンごとの値は読まれない。
    "Deploy-Private-DNS-Zones" = "PrivateDnsZoneId[0-9]*$"
  }

  # ネットワークのガードレールのうち、基盤の部品がないと満たせないもの。部品がないときは、その 1 本だけを無効にする。
  # - 「VNet を DDoS 保護プランに関連付ける」: プランがないとき
  # 「サブネットに経路表を付ける」は、いつも拒否にする。払い出しは、ファイアウォールがなくても経路表を作って
  # サブネットに付けるので、free でも満たせる（ハブのサブネットは hub-exemptions.tf で外す）。
  ddos_plan_exists = local.toggles.ddos_protection == "network"
  # VNet をプランに関連付ける割り当て（Modify）。修復用の ID は、VNet に書くロール（ライブラリが出す）に加えて、
  # プランに参加する権限（ddosProtectionPlans/join/action）と、VNet が範囲を受けた IPAM のプールへの関連付けの
  # 権限が要る。ライブラリはどちらのロールも出さないので、main.tf で足す。足す前は、修復が断られた（production、2026-12-20）。
  ddos_join_assignment_names = ["enable-ddos-vnet", "enforce-gr-network0"]
  network_guardrail = {
    policy_assignments = {
      "Enforce-GR-Network0" = {
        parameters = {
          ddosPlanResourceId = jsonencode({ value = local.ddos_plan_exists ? local.resources.ddos_protection_plan_id : "" })
          vnetModifyDdos     = jsonencode({ value = local.ddos_plan_exists ? "Modify" : "Disabled" })
          subnetUdr          = jsonencode({ value = "Deny" })
        }
      }
    }
  }

  # ストレージのガードレールのうち、クラシックの Defender for Storage を、ストレージごとに有効にするもの
  # （Dine-Storage-Threat-Protection。Azure では非推奨）を止める。Defender for Cloud のプランは、
  # 基盤が Terraform でサブスクリプションごとに決める（ADR-0041、FR-SEC-02）。
  storage_guardrail = {
    "Enforce-GR-Storage0" = {
      parameters = {
        storageThreatProtection = jsonencode({ value = "Disabled" })
      }
    }
  }

  ai_models_limited = length(module.config.ai_models.publishers) + length(module.config.ai_models.assets) > 0

  # 割り当てのパラメーターのうち、「既定値」では渡せないもの。
  policy_assignments_to_modify = {
    (local.hierarchy.groups["platform"].id) = {
      policy_assignments = merge(local.network_guardrail.policy_assignments, local.storage_guardrail)
    }
    (local.hierarchy.groups["landingzones"].id) = {
      policy_assignments = merge(local.network_guardrail.policy_assignments, local.storage_guardrail, {
        # 利用者の VNet がアドレスを取ってよい IPAM プールを持つ Network Manager
        "Deny-VNet-Without-Ipam" = {
          parameters = {
            networkManagerId = jsonencode({ value = local.resources.network_manager_id })
          }
        }
        # Foundry に置いてよいモデル（config/settings.yaml の ai_models）。両方とも空なら、制限しない。
        "Deny-AI-Unapproved-Model" = {
          parameters = {
            effect            = jsonencode({ value = local.ai_models_limited ? "Deny" : "Disabled" })
            allowedPublishers = jsonencode({ value = module.config.ai_models.publishers })
            allowedAssetIds   = jsonencode({ value = module.config.ai_models.assets })
          }
        }
      })
    }
    (local.hierarchy.groups["management"].id) = {
      policy_assignments = {
        # AMBA の「ワークスペースの 1 日の取り込み上限に達した」アラート。この基盤は上限を置かない
        # （docs/design/DES-004-management.md の 4 章）ので、ルールを作らない。
        "Deploy-AMBA-Management" = {
          parameters = {
            LAWDailyCapLimitPolicyEffect = jsonencode({ value = "disabled" })
          }
        }
      }
    }
    (local.hierarchy.top_id) = {
      policy_assignments = {
        # 監査ログの送り先（この基盤だけの割り当てなので、ライブラリの「既定値」では渡らない）
        "Deploy-Diag-LogsAudit" = {
          parameters = {
            logAnalytics = jsonencode({ value = local.resources.log_analytics_workspace_id })
          }
        }
      }
    }
  }
}
