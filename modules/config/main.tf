# 基盤設定を読む。全スタックがこのモジュールを通して設定を読む。
# Python の alzkit.config・alzkit.naming と同じ値を返す（tests/unit/test_terraform_parity.py が一致を確認する）。

locals {
  # 基盤全体の入力は、2 つのファイルに分かれている。種まきで決めるもの（platform.yaml）と、
  # 運用で変えるもの（settings.yaml。ポータルの申請が書き換える）。
  platform = merge(
    yamldecode(file("${var.config_dir}/platform.yaml")),
    yamldecode(file("${var.config_dir}/settings.yaml")),
  )

  # 切り替え項目の値は、プロファイルで決まる。settings.yaml の toggles に書いた項目だけは、
  # プロファイルの値に替わる（ADR-0035）。
  toggles = merge(
    yamldecode(file("${var.config_dir}/profiles/${local.platform.profile}.yaml")).toggles,
    try(local.platform.toggles, {}),
  )

  regions         = local.platform.regions
  primary_regions = [for name, region in local.regions : name if region.role == "primary"]
}

# 命名規則。スタック間の値の受け渡しは、ここで組み立てた名前と ID で行う。
# Python の alzkit.naming と同じ規則（tests/unit/test_terraform_parity.py が一致を確認する）。
locals {
  root_id       = local.platform.root_id
  primary_short = local.regions[one(local.primary_regions)].short_name

  control_plane_subscription_id = local.platform.control_plane.subscription_id
  control_plane_resource_group  = "rg-${local.root_id}-control-${local.primary_short}"
  control_plane_resource_group_id = join("/", [
    "/subscriptions", local.control_plane_subscription_id,
    "resourceGroups", local.control_plane_resource_group,
  ])

  # ストレージアカウント名は全世界で一意にする必要がある。サブスクリプション ID から決める。
  state_storage_account = "st${local.root_id}tf${substr(sha256(local.control_plane_subscription_id), 0, 8)}"

  github = local.platform.github
}

# 種まきの結果（config/seed.yaml）。種まきがまだなら、空。
locals {
  seed_path = "${var.config_dir}/seed.yaml"
  seed      = fileexists(local.seed_path) ? yamldecode(file(local.seed_path)) : {}
}

# ポータルのリソースの置き場所と名前。常設部分のサブスクリプションに置く。
locals {
  portal_resource_group = "rg-${local.root_id}-portal-${local.primary_short}"
  portal_resource_group_id = join("/", [
    "/subscriptions", local.control_plane_subscription_id,
    "resourceGroups", local.portal_resource_group,
  ])
  # ストレージアカウント名は全世界で一意にする必要がある。state 用と同じ決め方にする。
  portal_storage_account    = "st${local.root_id}pt${substr(sha256(local.control_plane_subscription_id), 0, 8)}"
  portal_storage_account_id = "${local.portal_resource_group_id}/providers/Microsoft.Storage/storageAccounts/${local.portal_storage_account}"
  portal_releases_container = "releases"
  portal_environment        = "cae-${local.root_id}-portal-${local.primary_short}"
  portal_app                = "ca-${local.root_id}-portal"
  portal_identity           = "id-${local.root_id}-portal"
  portal_records_table      = "records"
  # キーコンテナーの名前も、全世界で一意にする必要がある。
  portal_vault        = "kv${local.root_id}pt${substr(sha256(local.control_plane_subscription_id), 0, 8)}"
  portal_signing_role = "${local.root_id}-portal-signing"
  portal_mail_role    = "${local.root_id}-portal-mail"
  portal_notify_job   = "caj-${local.root_id}-notify"
  # 定期通知をメールでも送るときに作る、メールの送信元と送信の窓口。
  # 窓口の名前は、接続先のホスト名になるので、全世界で一意にする必要がある。
  portal_communication_provider = "${local.portal_resource_group_id}/providers/Microsoft.Communication"
  portal_email_service          = "ecs-${local.root_id}-portal"
  portal_communication          = "acs-${local.root_id}-portal-${substr(sha256(local.control_plane_subscription_id), 0, 8)}"
  # エージェントの置き場所（Foundry のリソース）と、それを扱うためのロール。種まきが作る（ADR-0036）。
  # 名前は接続先のホスト名になるので、全世界で一意にする。
  portal_foundry        = "aif-${local.root_id}-portal-${substr(sha256(local.control_plane_subscription_id), 0, 8)}"
  portal_agent_projects = "${local.root_id}-agent-projects"
  portal_agent_models   = "${local.root_id}-agent-models"
}

# 定期通知（config/settings.yaml の notifications）。
locals {
  # 重要と定めたポリシー（policies）は、書かなければ、なし。
  notifications = merge({ policies = [] }, local.platform.notifications, {
    # ジョブを動かす時刻（協定世界時の cron）。日本時間の朝 8 時すぎ。週 1 回なら月曜。
    schedule = local.platform.notifications.frequency == "daily" ? "17 23 * * *" : "17 23 * * 0"
  })
}

# 払い出したサブスクリプションで、Foundry に置いてよいモデル（config/settings.yaml の ai_models）。
# 書かなければ、制限しない。
locals {
  ai_models = merge({ publishers = [], assets = [] }, try(local.platform.ai_models, {}))
}

# ポリシーのマネージド ID に割り当ててよいロール（config/policy-roles.yaml）。
locals {
  policy_role_ids = [for role in yamldecode(file("${var.config_dir}/policy-roles.yaml")).roles : role.id]
}

# ポリシーの設定（config/policy.yaml）。
locals {
  policy = yamldecode(file("${var.config_dir}/policy.yaml"))
  # 割り当てないポリシー。この基盤では使わないもの（removed_assignments）と、切り替え項目が無効のもの
  # （gated_assignments）。
  # equals があれば、項目がその値のときだけ割り当てる。なければ、項目が true のときに割り当てる。
  excluded_policy_assignments = sort(distinct(flatten(concat(
    [for item in local.policy.removed_assignments : item.assignments],
    [
      for gate in local.policy.gated_assignments : gate.assignments
      if tostring(local.toggles[gate.toggle]) != tostring(try(gate.equals, true))
    ],
  ))))

  # MCSB から基盤全体で除外するポリシー。基盤の設計で決めたもの（policy.yaml）のうち、いまの
  # 切り替え項目で効くものと、運用で足したもの（settings.yaml。ポータルの「基盤全体の適用除外」）。
  # management_groups を省略したものは、最上位の管理グループ（root）に掛ける。
  benchmark_exemptions = [
    for item in concat(try(local.policy.benchmark_exemptions, []), try(local.platform.benchmark_exemptions, [])) : {
      name              = item.name
      category          = item.category
      reason            = item.reason
      policies          = [for guid in item.policies : lower(guid)]
      management_groups = try(item.management_groups, ["root"])
    }
    if try(item.toggle, null) == null || tostring(try(local.toggles[item.toggle], "")) == tostring(try(item.equals, true))
  ]
}

# Defender for Cloud の有料プラン。設定に書く名前 => Azure 側のプランの名前と、その中身。
# Python の alzkit.naming.DEFENDER_PLANS と同じ内容（tests/unit/test_terraform_parity.py が一致を確認する）。
locals {
  # sub_plan は、プランに段階があるときの段階。extensions は、プランの中で個別に入り切りする機能。
  # 書いていない機能は、Azure の既定のままにする。
  defender_plans = {
    resource_manager      = { name = "Arm", sub_plan = "PerSubscription", extensions = {} }
    key_vault             = { name = "KeyVaults", sub_plan = "PerKeyVault", extensions = {} }
    servers_p1            = { name = "VirtualMachines", sub_plan = "P1", extensions = {} }
    servers_p2            = { name = "VirtualMachines", sub_plan = "P2", extensions = {} }
    app_service           = { name = "AppServices", sub_plan = null, extensions = {} }
    sql                   = { name = "SqlServers", sub_plan = null, extensions = {} }
    sql_on_vm             = { name = "SqlServerVirtualMachines", sub_plan = null, extensions = {} }
    open_source_databases = { name = "OpenSourceRelationalDatabases", sub_plan = null, extensions = {} }
    cosmos_db             = { name = "CosmosDbs", sub_plan = null, extensions = {} }
    # すべての機能を書く（プランは、書いた内容をそのまま置く。modules/subscription-settings/defender.tf）。
    # 値は、プランを有効にしたときの Azure の既定と同じ。センサーは、Defender が自分でポリシーを割り当てて
    # AKS に入れる（基盤の外で割り当てが増える）ので、使わない。
    containers = {
      name     = "Containers"
      sub_plan = null
      extensions = {
        AgentlessDiscoveryForKubernetes             = false
        AgentlessVmScanning                         = false
        ContainerIntegrityContribution              = false
        ContainerRegistriesVulnerabilityAssessments = true
        ContainerSensor                             = false
      }
    }
    # 機密データの検出は、CSPM と Storage のプランで連動する（片方を変えると、もう片方も変わる）。
    # CSPM を拡張の指定なしで更新すると、Storage の分まで無効に戻るので、両方に同じ値を書く。実環境で確かめた。
    cspm = {
      name       = "CloudPosture"
      sub_plan   = null
      extensions = { SensitiveDataDiscovery = true }
    }
    ai = { name = "AI", sub_plan = null, extensions = {} }
    # アップロード時のマルウェアスキャンは、スキャンした量に応じて別に費用がかかり、
    # ストレージアカウントのリソースグループに Event Grid のリソースを作るので、無効にする。
    storage = {
      name     = "StorageAccounts"
      sub_plan = "DefenderForStorageV2"
      extensions = {
        OnUploadMalwareScanning = false
        SensitiveDataDiscovery  = true
      }
    }
  }
}

# Microsoft Cloud Security Benchmark（MCSB）の割り当て。最上位の管理グループに、ALZ のライブラリが
# 割り当てる（v1 は Defender for Cloud の既定、v2 は新しい版。v1 のポリシーは、すべて v2 にもある）。
# 版 => 割り当ての名前と、イニシアティブの名前（GUID）。適用除外の mcsb は、両方にまとめて掛ける。
# Python の alzkit.naming.BENCHMARK と同じ内容（tests/unit/test_terraform_parity.py が一致を確認する）。
locals {
  benchmark = {
    v1 = { assignment = "Deploy-ASC-Monitoring", initiative = "1f3afdf9-d0c9-4c3d-847f-89da613e70a8" }
    v2 = { assignment = "Deploy-MCSB2-Monitoring", initiative = "e3ec7e09-768c-4b64-882c-fcada3772047" }
  }
}

# スタックの一覧（config/stacks.yaml）。
locals {
  stacks = [
    for stack in yamldecode(file("${var.config_dir}/stacks.yaml")).stacks : {
      name           = stack.name
      identity       = stack.identity
      layer          = stack.layer
      resource_types = stack.resource_types
      # このスタックが、デプロイ先のサブスクリプションに登録するリソースプロバイダー。
      resource_providers = try(stack.resource_providers, [])
    }
  ]
}

# ログの保存先の設定（config/logging.yaml）。
locals {
  logging_raw = yamldecode(file("${var.config_dir}/logging.yaml"))
  logging = {
    retention_days      = local.logging_raw.workspace.retention_days
    entra_id_logs       = local.logging_raw.entra_id_logs
    long_term_retention = local.logging_raw.long_term_retention
    immutable_export    = local.logging_raw.immutable_export
  }
}

# エージェントのモデルと上限（config/agents.yaml）。ポータルのスタックが、モデルを置く。
locals {
  agents = yamldecode(file("${var.config_dir}/agents.yaml"))
}

# 管理グループの階層（config/management-groups.yaml）。
# 本番の階層（root）と検証用の階層（canary）は、同じ構成になる。
# Python の alzkit.config・alzkit.naming と同じ規則（tests/unit/test_terraform_parity.py が一致を確認する）。
locals {
  hierarchy_groups = yamldecode(file("${var.config_dir}/management-groups.yaml")).management_groups

  top_ids = {
    root   = local.root_id
    canary = "${local.root_id}-canary"
  }

  hierarchies = {
    for key, top_id in local.top_ids : key => {
      top_id            = top_id
      top_resource_id   = "/providers/Microsoft.Management/managementGroups/${top_id}"
      architecture_name = "${top_id}-hierarchy"
      groups = {
        for group in local.hierarchy_groups : group.name => {
          id           = "${top_id}-${group.name}"
          resource_id  = "/providers/Microsoft.Management/managementGroups/${top_id}-${group.name}"
          display_name = key == "root" ? group.display_name : "${group.display_name} (canary)"
          parent_id    = try(group.parent, null) == null ? top_id : "${top_id}-${group.parent}"
          # 最上位からの深さ（1 か 2）。Terraform は、深さごとにリソースを分けて順に作る。
          level = try(group.parent, null) == null ? 1 : 2
          # 基盤用サブスクリプションを置くのは、本番の階層だけ。
          subscriptions = {
            for name in(key == "root" ? try(group.subscriptions, []) : []) :
            name => local.platform.subscriptions[name]
          }
        }
      }
    }
  }
}

# 基盤のリソースの名前と ID。作るスタックと、それを参照するスタック（ポリシーなど）が、同じ値を使う。
# Python の alzkit.naming.platform_resources と同じ規則（tests/unit/test_terraform_parity.py が一致を確認する）。
locals {
  management_subscription   = "/subscriptions/${local.platform.subscriptions.management}"
  connectivity_subscription = "/subscriptions/${local.platform.subscriptions.connectivity}"

  logs_resource_group = "rg-${local.root_id}-logs-${local.primary_short}"
  # ストレージ（フローログの書き込み先と、ログの不変の書き出し先）の名前の末尾。名前は全世界で一意にする必要があるので、
  # 管理用サブスクリプションの ID から決める（名前の上限の 24 文字に収まるよう、6 文字）。
  flow_log_storage_suffix = substr(sha256(local.platform.subscriptions.management), 0, 6)
  logs_resource_group_id  = "${local.management_subscription}/resourceGroups/${local.logs_resource_group}"
  log_archive_group       = "rg-${local.root_id}-archive-${local.primary_short}"
  log_archive_group_id    = "${local.management_subscription}/resourceGroups/${local.log_archive_group}"
  log_archive_storage     = "st${local.root_id}la${local.primary_short}${local.flow_log_storage_suffix}"
  security_group          = "rg-${local.root_id}-security-${local.primary_short}"
  security_group_id       = "/subscriptions/${local.platform.subscriptions.security}/resourceGroups/${local.security_group}"
  operations_workspace    = "law-${local.root_id}-${local.primary_short}"
  sentinel_workspace      = "law-${local.root_id}-sentinel-${local.primary_short}"
  dns_resource_group      = "rg-${local.root_id}-dns-${local.primary_short}"
  custom_dns_group        = "rg-${local.root_id}-dns-custom-${local.primary_short}"
  network_resource_group  = "rg-${local.root_id}-network-${local.primary_short}"
  network_manager_id      = "${local.connectivity_subscription}/resourceGroups/${local.network_resource_group}/providers/Microsoft.Network/networkManagers/avnm-${local.root_id}"

  # ハブのサブネットの位置。cidrsubnet(ハブの範囲, newbits, index)（DES-005 の 8.1）。部品を足しても外しても、
  # ほかのサブネットの範囲は動かない。接続のスタックがサブネットを作り、払い出しのスタックが、
  # ファイアウォールのプライベート IP を出すのに使う。
  hub_subnet_layout = {
    AzureFirewallSubnet           = { newbits = 4, index = 0, delegation = null }
    AzureFirewallManagementSubnet = { newbits = 4, index = 1, delegation = null }
    GatewaySubnet                 = { newbits = 4, index = 2, delegation = null }
    AzureBastionSubnet            = { newbits = 4, index = 3, delegation = null }
    snet-dns-in                   = { newbits = 6, index = 16, delegation = "Microsoft.Network/dnsResolvers" }
    snet-dns-out                  = { newbits = 6, index = 17, delegation = "Microsoft.Network/dnsResolvers" }
  }

  # AI の一式（払い出しの定義の services.ai。docs/adr/ADR-0053）の、AI の入口（API Management）に要る適用除外。
  # Standard v2 は、VNet への統合もプライベートエンドポイントも使えるが、組み込みポリシーが認める SKU の一覧
  # （パラメーターでも足せない）にまだない。もう 1 本は、昔からある管理用の口（tenant/access）を閉じる自動修復で、
  # Standard v2 にはその口がなく、修復が毎回失敗する（MethodNotAllowedInPricingTier。2026-12-27、実環境で確認）。
  # AI のリソースグループだけ、この 2 本だけを外す。
  # Python の alzkit.naming.AI_GATEWAY_EXEMPTION と同じ内容（tests/unit/test_terraform_parity.py が確かめる）。
  ai_gateway_exemption = {
    name       = "ai-gateway-standard-v2"
    assignment = "landingzones/Enforce-GR-APIM0"
    policies   = ["Deny-Apim-Sku-Vnet", "Dine-Apim-Public-NetworkAccess"]
    category   = "mitigated"
    reason     = "AI の入口に使う API Management の Standard v2 は、VNet への統合とプライベートエンドポイントを使えますが、ポリシーが認める SKU の一覧に、まだ入っていません。古い管理用の口を閉じる修復は、Standard v2 にその口がないので、外します。"
  }

  # AI ワークロード用の VNet（払い出しの定義の networks.<リージョン>.ai。docs/adr/ADR-0045）。基盤が、利用者のサブネットより
  # 前に、この順で作る。Python の alzkit.naming.AI_NETWORK と同じ内容（tests/unit/test_terraform_parity.py が確かめる）。
  ai_network = {
    # VNet の大きさの上限（プレフィックス長）。/21 以上。
    max_size = 21
    subnets = [
      # Foundry Agent Service のエージェント。/27 以上で、本番の負荷なら /24 から（Microsoft の文書）。
      { name = "snet-agents", size = 24, delegation = "Microsoft.App/environments" },
      # MCP サーバー（Container Apps の環境。ワークロードプロファイルは /27 以上）。
      { name = "snet-mcp", size = 26, delegation = "Microsoft.App/environments" },
      # AI の部品（Foundry、AI Search、Cosmos DB、ストレージなど）のプライベートエンドポイント。
      { name = "snet-pe", size = 26, delegation = null },
      # AI の入口（API Management）から、閉域の Foundry への出口。/27 以上（Microsoft の文書）。
      { name = "snet-gateway", size = 27, delegation = "Microsoft.Web/serverFarms" },
    ]
    # ファイアウォールがあるとき、払い出しのルールに足すもの。エージェントのサブネットから通す必要のある宛先
    # （Microsoft の文書）。{region} は、VNet のリージョンに置き換える。
    firewall_rules = [
      {
        name        = "ai-entra-id"
        description = "AI ワークロード: エージェントが Entra ID にサインインする"
        type        = "network"
        protocols   = ["TCP"]
        addresses   = ["AzureActiveDirectory"]
        ports       = ["443"]
      },
      {
        name        = "ai-identity"
        description = "AI ワークロード: エージェントが ID のトークンを得る"
        type        = "application"
        protocols   = ["Https"]
        fqdns       = ["login.microsoftonline.com", "{region}.login.microsoft.com", "control-{region}.identity.azure.net"]
      },
      {
        name        = "ai-code"
        description = "AI ワークロード: ソースコードからエージェントを作るときに、土台のコンテナーを取る"
        type        = "application"
        protocols   = ["Https"]
        fqdns       = ["mcr.microsoft.com", "*.data.mcr.microsoft.com", "*.login.microsoft.com"]
      },
    ]
  }

  # アドレスのプール。リージョンの範囲のうち、先頭の 16 分の 1 を基盤用（ハブなど）、後ろ半分を払い出し用にする。
  ipam_pools = {
    for name, region in local.regions : name => {
      region = {
        id             = "${local.network_manager_id}/ipamPools/ipam-${local.root_id}-${region.short_name}"
        address_prefix = region.address_space
      }
      platform = {
        id             = "${local.network_manager_id}/ipamPools/ipam-${local.root_id}-${region.short_name}-platform"
        address_prefix = cidrsubnet(region.address_space, 4, 0)
      }
      landingzones = {
        id             = "${local.network_manager_id}/ipamPools/ipam-${local.root_id}-${region.short_name}-landingzones"
        address_prefix = cidrsubnet(region.address_space, 1, 1)
      }
    }
  }
  # アドレスの予約を入れるプール。範囲を含むプールのうち、いちばん狭いもの（払い出し用、基盤用、
  # どちらでもなければリージョン）。「含む」は、予約のほうが狭く、予約の先頭のアドレスを
  # プールの大きさで丸めると、プールの範囲になること。
  reservation_pool_ids = {
    for item in try(local.platform.reservations, []) : item.name => [
      for pool in flatten([
        for region in values(local.ipam_pools) : [region.landingzones, region.platform, region.region]
      ]) : pool.id
      if tonumber(split("/", item.prefix)[1]) >= tonumber(split("/", pool.address_prefix)[1])
      && cidrsubnet("${split("/", item.prefix)[0]}/${split("/", pool.address_prefix)[1]}", 0, 0) == pool.address_prefix
    ][0]
  }

  platform_resources = {
    # ログ基盤（管理用サブスクリプション）
    logs_resource_group_name     = local.logs_resource_group
    logs_resource_group_id       = local.logs_resource_group_id
    log_analytics_workspace_name = local.operations_workspace
    log_analytics_workspace_id   = "${local.logs_resource_group_id}/providers/Microsoft.OperationalInsights/workspaces/${local.operations_workspace}"
    # 不変ストレージへのログの書き出し先（ADR-0042）。基盤を削除しても残す
    log_archive_resource_group_name  = local.log_archive_group
    log_archive_resource_group_id    = local.log_archive_group_id
    log_archive_storage_account_name = local.log_archive_storage
    log_archive_storage_account_id   = "${local.log_archive_group_id}/providers/Microsoft.Storage/storageAccounts/${local.log_archive_storage}"
    # Microsoft Sentinel のワークスペース（セキュリティ用サブスクリプション。sentinel が有効なときだけ作る）
    security_resource_group_name = local.security_group
    security_resource_group_id   = local.security_group_id
    sentinel_workspace_name      = local.sentinel_workspace
    sentinel_workspace_id        = "${local.security_group_id}/providers/Microsoft.OperationalInsights/workspaces/${local.sentinel_workspace}"
    # Azure Monitor エージェント用の ID と、データ収集ルール
    monitor_agent_identity_name = "id-${local.root_id}-ama-${local.primary_short}"
    monitor_agent_identity_id   = "${local.logs_resource_group_id}/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-${local.root_id}-ama-${local.primary_short}"
    # AMBA のログ検索のアラートが、ワークスペースを読むのに使う ID（amba が有効なときだけ作る）
    amba_identity_name = "id-${local.root_id}-amba-${local.primary_short}"
    amba_identity_id   = "${local.logs_resource_group_id}/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-${local.root_id}-amba-${local.primary_short}"
    data_collection_rule_ids = {
      for name in ["vminsights", "changetracking"] :
      name => "${local.logs_resource_group_id}/providers/Microsoft.Insights/dataCollectionRules/dcr-${local.root_id}-${name}-${local.primary_short}"
    }
    # 基盤用サブスクリプションの予算
    budget_ids = {
      for name, subscription_id in local.platform.subscriptions :
      name => "/subscriptions/${subscription_id}/providers/Microsoft.Consumption/budgets/budget-${local.root_id}-${name}"
    }
    # Private DNS ゾーン（接続用サブスクリプション）
    dns_resource_group_name = local.dns_resource_group
    dns_resource_group_id   = "${local.connectivity_subscription}/resourceGroups/${local.dns_resource_group}"
    # カスタムの Private DNS ゾーン（払い出しの定義の private_dns_zones）。接続のスタックが作り、
    # 払い出しのスタックが、この中にゾーンを作る
    custom_dns_resource_group_name = local.custom_dns_group
    custom_dns_resource_group_id   = "${local.connectivity_subscription}/resourceGroups/${local.custom_dns_group}"
    # ネットワークの管理（AVNM）と、アドレスのプール。接続用サブスクリプションに置く
    network_manager_id = local.network_manager_id
    # リージョンごとのネットワークのリソース
    network_regions = {
      for name, region in local.regions : name => {
        resource_group_id      = "${local.connectivity_subscription}/resourceGroups/rg-${local.root_id}-network-${region.short_name}"
        hub_virtual_network_id = "${local.connectivity_subscription}/resourceGroups/rg-${local.root_id}-network-${region.short_name}/providers/Microsoft.Network/virtualNetworks/vnet-${local.root_id}-hub-${region.short_name}"
        # VNet フローログの書き込み先（ADR-0041）。運用ログのリソースグループに、リージョンごとに置く
        flow_log_storage_account_name = "st${local.root_id}fl${region.short_name}${local.flow_log_storage_suffix}"
        flow_log_storage_account_id   = "${local.logs_resource_group_id}/providers/Microsoft.Storage/storageAccounts/st${local.root_id}fl${region.short_name}${local.flow_log_storage_suffix}"
        # production だけの部品（firewall が有効なときだけ作る）。払い出しが、ポリシーに払い出しごとのルールを足し、
        # ゲートウェイ用の経路表にスポークへの経路を足す
        firewall_id = "${local.connectivity_subscription}/resourceGroups/rg-${local.root_id}-network-${region.short_name}/providers/Microsoft.Network/azureFirewalls/afw-${local.root_id}-${region.short_name}"
        # ポリシーの名前に SKU が入る。SKU を変えると、その SKU のポリシーを作り直す（ADR-0049）
        firewall_policy_id     = "${local.connectivity_subscription}/resourceGroups/rg-${local.root_id}-network-${region.short_name}/providers/Microsoft.Network/firewallPolicies/afwp-${local.root_id}-${region.short_name}-${lower(local.toggles.firewall_sku)}"
        gateway_route_table_id = "${local.connectivity_subscription}/resourceGroups/rg-${local.root_id}-network-${region.short_name}/providers/Microsoft.Network/routeTables/rt-${local.root_id}-gateway-${region.short_name}"
        # DNS Private Resolver の転送ルールセット（dns_private_resolver が有効なときだけ作る）。AI ワークロード用の VNet を、払い出しがリンクする
        forwarding_ruleset_id = "${local.connectivity_subscription}/resourceGroups/rg-${local.root_id}-network-${region.short_name}/providers/Microsoft.Network/dnsForwardingRulesets/dnsfrs-${local.root_id}-${region.short_name}"
        ipam_pools            = local.ipam_pools[name]
        # スポークの VNet を入れるネットワークグループ。corp はハブにつなぐ。online はつながない。
        network_group_ids = {
          for group in ["corp", "online"] :
          group => "${local.network_manager_id}/networkGroups/ng-${local.root_id}-${group}-${region.short_name}"
        }
      }
    }
    # アドレスの予約（Azure の外で使っている範囲）。プールの下の、静的な割り当てとして作る
    reservations = {
      for item in try(local.platform.reservations, []) : item.name => {
        id             = "${local.reservation_pool_ids[item.name]}/staticCidrs/${item.name}"
        pool_id        = local.reservation_pool_ids[item.name]
        address_prefix = item.prefix
        description    = item.description
      }
    }
    # Azure が、VNet のあるサブスクリプションのリージョンごとに自動で作る Network Watcher。
    # VNet フローログは、この下に置く（名前は name_prefix にリージョンを続けたもの）
    network_watcher = {
      resource_group_name = "NetworkWatcherRG"
      name_prefix         = "NetworkWatcher_"
    }
    # DDoS ネットワーク保護プラン（ddos_protection が network のときだけ作る）
    ddos_protection_plan_id = "${local.connectivity_subscription}/resourceGroups/${local.network_resource_group}/providers/Microsoft.Network/ddosProtectionPlans/ddos-${local.root_id}-${local.primary_short}"
    # サブスクリプションごとに 1 つずつ置く設定（modules/subscription-settings）。名前は、どのサブスクリプションでも同じ
    subscription_settings = {
      activity_log_setting_name          = "to-${local.operations_workspace}"
      sentinel_setting_name              = "to-${local.sentinel_workspace}"
      service_health_resource_group_name = "rg-${local.root_id}-service-health-${local.primary_short}"
      service_health_action_group_name   = "ag-${local.root_id}-service-health"
      service_health_alert_name          = "alert-${local.root_id}-service-health"
      # AMBA のアラートの置き場所と、その通知（amba が有効なときだけ作る）
      amba_resource_group_name        = "rg-${local.root_id}-amba-${local.primary_short}"
      amba_alert_processing_rule_name = "apr-${local.root_id}-amba"
      # 通知が AMBA のアラートと見分ける、ルールの説明の文字列（どれかを含む）。AMBA のルールの説明は
      # 「AMBA-ALZ: 」で始まる。始まらないのは、Application Insights の削除のルールだけ（サービス正常性の
      # ルールも始まらないが、割り当てない）。ライブラリの更新で増えたら、plan の検査が知らせる。
      amba_alert_descriptions = ["AMBA-ALZ:", "Activity Log Application Insights Delete Alert"]
    }
  }
}

# bootstrap スタックが作るロール（stacks/bootstrap/roles.tf の custom_roles）の ID。
# 本番の階層の最上位の管理グループに定義する。ほかのスタックも、ロールを割り当てるときに使う。
# 名前空間を変えると、ロールが作り直しになる。
locals {
  custom_role_keys = [
    "dns_records",
    "flow_log_destination",
    "log_destination",
    "network_manager_scope",
    "policy_exemption",
    "portal_addresses",
    "vending_dns",
    "vending_network",
  ]
  custom_role_ids = {
    for key in local.custom_role_keys :
    key => uuidv5("0f3b4e0c-63b4-4b0e-9d8e-3f2f3d5b7c21", "${local.hierarchies["root"].top_resource_id}/${replace(key, "_", "-")}")
  }
}

# Private Link 用の Private DNS ゾーン（config/private-dns-zones.yaml）。接続のスタックが作り、
# 払い出しのスタックがスポークにリンクする。
locals {
  private_dns = yamldecode(file("${var.config_dir}/private-dns-zones.yaml"))

  # {regionName} と {regionCode} は、主リージョンの名前と略号に置き換える（ポリシーと同じ規則）。
  private_dns_zone_names = [
    for name in local.private_dns.zones :
    replace(replace(name, "{regionName}", one(local.primary_regions)), "{regionCode}", local.private_dns.backup_region_codes[one(local.primary_regions)])
  ]
}

# 払い出しの定義（config/landing-zones/<名前>.yaml）。キーは払い出しの名前。
# 取り消した払い出し（removed: true）は、定義がないものとして扱う。作ったものは、次の apply で消える。
locals {
  landing_zone_files = {
    for file in fileset("${var.config_dir}/landing-zones", "*.yaml") :
    trimsuffix(file, ".yaml") => yamldecode(file("${var.config_dir}/landing-zones/${file}"))
  }
  landing_zones = {
    for name, definition in local.landing_zone_files :
    name => merge(definition, try({
      # 適用除外の期限（書いたものだけ）。YAML の日付は、引用符なしで書くと時刻つきで読まれるので、
      # 日付の部分だけにそろえる（Python の alzkit.config.read_yaml も、日付を、書いたとおりの文字列で読む）。
      exemptions = [
        for item in definition.exemptions : merge(item, can(item.expires) ? { expires = substr(item.expires, 0, 10) } : {})
      ]
    }, {}))
    if !try(definition.removed, false)
  }
}

# チームの定義（config/teams/<名前>.yaml）。キーはチームの名前。
# チームは Entra ID のセキュリティグループになる（stacks/entra）。名前は命名規則で決める。
locals {
  teams = {
    for file in fileset("${var.config_dir}/teams", "*.yaml") :
    trimsuffix(file, ".yaml") => yamldecode(file("${var.config_dir}/teams/${file}"))
  }
  team_group_prefix       = "${local.root_id}-team-"
  application_name_prefix = "${local.root_id}-app-"
}
