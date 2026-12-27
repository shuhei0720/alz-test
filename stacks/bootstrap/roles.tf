# CI 用の ID と、ポータルの ID に与える権限。ここにないロールは与えない。

locals {
  role = merge(
    {
      communication_owner             = "09976791-48a7-449e-bb21-39d1a415f350"
      container_apps_contributor      = "358470bc-b998-42bd-ab17-a7e34c199c0f"
      container_apps_jobs_contributor = "4e3d2b60-56ae-4dc6-a233-09c8e5a82e68"
      container_apps_jobs_operator    = "b9a307c4-5aa3-4b52-ba60-2b17c136cd7b"
      cost_management_contributor     = "434105ed-43f6-45c7-a02f-909b2ba83430"
      cost_management_reader          = "72fafb9e-0641-4937-9268-a91bfd8191a3"
      foundry_user                    = "53ca6127-db72-4b80-b1b0-d745d6d5456d"
      managed_identity_operator       = "f1a07417-d97a-45cb-824c-7a7467783830"
      management_group_contributor    = "5d58bcaf-24a5-4b20-bdb6-eed9f69fbe4c"
      monitoring_contributor          = "749f88d5-cbae-40b8-bcfc-e573ddc772fa"
      owner                           = "8e3af657-a8ff-443c-a75c-2fe8c4bcb635"
      reader                          = "acdd72a7-3385-48ef-bd42-f606fba81ae7"
      resource_policy_contributor     = "36243c78-bf99-498c-9df9-86d9f8d28608"
      rbac_administrator              = "f58310d9-a9f6-439a-9e8d-f62e7b41a168"
      storage_blob_data_contributor   = "ba92f5b4-2d11-453d-a403-e96b0029c9fe"
      storage_blob_data_reader        = "2a2b9908-6ea1-4ae2-8e65-a410df84e7d1"
      storage_table_data_contributor  = "0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3"
      # 種まきが作るロール。GitHub App の秘密鍵の取り込みと、その鍵での署名だけができる。
      portal_signing = basename(local.portal.signing_role_id)
      # 種まきが作るロール。定期通知のメールを送ることだけができる。
      portal_mail = basename(local.portal.mail_role_id)
      # 種まきが作るロール。エージェントのプロジェクトと、その接続を作ることだけができる。
      agent_projects = basename(local.portal.agent_projects_role_id)
      # 種まきが作るロール。エージェントのモデルとコンテンツフィルターを置くことだけができる。
      agent_models = basename(local.portal.agent_models_role_id)
    },
    # このスタックが作るロール（下の custom_roles）。ID は modules/config が決める（ほかのスタックも使う）。
    { for key in keys(local.custom_roles) : key => module.config.custom_role_ids[key] },
  )

  # 組み込みロールでは範囲が広すぎるところに使う、操作を 1 つずつ列挙したロール。
  # 本番の階層の最上位の管理グループに定義する。名前は <root_id>-<キー>。
  custom_roles = {
    # ネットワークの管理（AVNM）の範囲に管理グループを指定するには、その管理グループで
    # 仮想ネットワークに書き込める必要がある。満たす組み込みロールは、ネットワーク共同作成者など広いものだけ。
    network_manager_scope = {
      description = "ネットワークの管理（AVNM）が、この管理グループを範囲にするために要る操作だけを持つ。"
      actions     = ["Microsoft.Network/virtualNetworks/write"]
    }
    # 払い出した VNet を、接続用サブスクリプションの共有リソースに結び付ける。
    # アドレスのプールからの割り当て、ネットワークグループへの出し入れ、Private DNS ゾーンへのリンク。
    # はじめの 8 個で、作成、変更、削除が通ることを、実環境で確かめた。
    # 最後の 1 つは、カスタムの Private DNS ゾーンを、ハブの VNet にリンクするためのもの。
    vending_network = {
      description = "払い出した VNet を、アドレスのプール、ネットワークグループ、Private DNS ゾーン、DNS の転送ルールセットに結び付け、ハブの VNet を Private DNS ゾーンにリンクし、プライベートエンドポイントの名前を Private DNS ゾーンに登録し、ファイアウォールに払い出しごとの経路とルールを足し、広げた VNet とハブのピアリングを同期する操作だけを持つ。"
      actions = [
        # AI ワークロード用の VNet を、DNS Private Resolver の転送ルールセットにリンクする（stacks/landing-zones/network.tf）。
        "Microsoft.Network/dnsForwardingRulesets/read",
        "Microsoft.Network/dnsForwardingRulesets/virtualNetworkLinks/delete",
        "Microsoft.Network/dnsForwardingRulesets/virtualNetworkLinks/read",
        "Microsoft.Network/dnsForwardingRulesets/virtualNetworkLinks/write",
        "Microsoft.Network/locations/dnsResolverOperationResults/read",
        "Microsoft.Network/locations/dnsResolverOperationStatuses/read",
        # ファイアウォールがある構成（stacks/landing-zones/firewall.tf）。ファイアウォールの IP を出すのにハブの VNet を読み、
        # GatewaySubnet の経路表に払い出しの経路を足し、払い出しの IP グループとルールのまとまりを作る。
        "Microsoft.Network/virtualNetworks/read",
        "Microsoft.Network/firewallPolicies/read",
        "Microsoft.Network/firewallPolicies/ruleCollectionGroups/delete",
        "Microsoft.Network/firewallPolicies/ruleCollectionGroups/read",
        "Microsoft.Network/firewallPolicies/ruleCollectionGroups/write",
        "Microsoft.Network/ipGroups/delete",
        "Microsoft.Network/ipGroups/join/action",
        "Microsoft.Network/ipGroups/read",
        "Microsoft.Network/ipGroups/write",
        "Microsoft.Network/routeTables/read",
        "Microsoft.Network/routeTables/routes/delete",
        "Microsoft.Network/routeTables/routes/read",
        "Microsoft.Network/routeTables/routes/write",
        "Microsoft.Network/networkManagers/ipamPools/associateResourcesToPool/action",
        "Microsoft.Network/networkManagers/ipamPools/read",
        "Microsoft.Network/networkManagers/networkGroups/staticMembers/delete",
        "Microsoft.Network/networkManagers/networkGroups/staticMembers/read",
        "Microsoft.Network/networkManagers/networkGroups/staticMembers/write",
        # AI の一式のプライベートエンドポイントの名前を、ハブの Private DNS ゾーンに登録する（modules/private-endpoint）。
        "Microsoft.Network/privateDnsZones/join/action",
        "Microsoft.Network/privateDnsZones/virtualNetworkLinks/delete",
        "Microsoft.Network/privateDnsZones/virtualNetworkLinks/read",
        "Microsoft.Network/privateDnsZones/virtualNetworkLinks/write",
        "Microsoft.Network/virtualNetworks/join/action",
        # 広げた VNet の、ハブ側のピアリング（AVNM が作る）を同期する（stacks/landing-zones/network.tf）。
        # 同期は、ピアリングを読んで、そのまま書き戻す（PUT）。
        "Microsoft.Network/virtualNetworks/virtualNetworkPeerings/read",
        "Microsoft.Network/virtualNetworks/virtualNetworkPeerings/write",
        # DDoS 保護プランがある構成。ポリシー（Modify）が、作る VNet にプランを付ける。付いたプランへの参加は、
        # VNet を作る ID の権限で確かめられる（ないと、VNet の作成が断られる）。
        "Microsoft.Network/ddosProtectionPlans/join/action",
      ]
    }
    # 払い出しの定義に書いたカスタムの Private DNS ゾーン（private_dns_zones）を、接続用サブスクリプションの
    # 専用のリソースグループに作り、VNet にリンクする。範囲は、そのリソースグループだけ
    # （接続のスタックが割り当てる。stacks/connectivity/dns.tf）。
    vending_dns = {
      description = "カスタムの Private DNS ゾーンと、その VNet へのリンクを、作成・変更・削除する操作だけを持つ。"
      actions = [
        "Microsoft.Network/privateDnsOperationResults/read",
        "Microsoft.Network/privateDnsOperationStatuses/read",
        "Microsoft.Network/privateDnsZones/delete",
        "Microsoft.Network/privateDnsZones/read",
        "Microsoft.Network/privateDnsZones/virtualNetworkLinks/delete",
        "Microsoft.Network/privateDnsZones/virtualNetworkLinks/read",
        "Microsoft.Network/privateDnsZones/virtualNetworkLinks/write",
        "Microsoft.Network/privateDnsZones/write",
        "Microsoft.Resources/subscriptions/resourceGroups/read",
      ]
    }
    # 使う人が、カスタムの Private DNS ゾーンのレコードを、登録・変更・削除する。払い出しのスタックが、
    # ゾーンごとに割り当てる。ゾーンそのもの（SOA を含む）と、VNet へのリンクは変えられない。
    dns_records = {
      description = "Private DNS ゾーンを読み、レコード（A、AAAA、CNAME、MX、PTR、SRV、TXT）を登録・変更・削除する操作だけを持つ。"
      actions = concat(
        [
          "Microsoft.Network/privateDnsOperationResults/read",
          "Microsoft.Network/privateDnsOperationStatuses/read",
          "Microsoft.Network/privateDnsZones/ALL/read",
          "Microsoft.Network/privateDnsZones/SOA/read",
          "Microsoft.Network/privateDnsZones/read",
          "Microsoft.Network/privateDnsZones/recordsets/read",
          "Microsoft.Network/privateDnsZones/virtualNetworkLinks/read",
        ],
        flatten([
          for type in ["A", "AAAA", "CNAME", "MX", "PTR", "SRV", "TXT"] : [
            for operation in ["delete", "read", "write"] : "Microsoft.Network/privateDnsZones/${type}/${operation}"
          ]
        ]),
      )
    }
    # 払い出しの定義に書いたポリシーの適用除外を作るために、管理グループの割り当てを読み、適用除外の対象に指定する。
    # 割り当てているイニシアティブも読む（除外するポリシーの名前を、plan で確かめる）。
    # 割り当てや定義そのものは変えられない。適用除外を置けるのは、所有者である、払い出したサブスクリプションの中だけ。
    # exempt/action がないと、サブスクリプションの所有者でも適用除外を作れないことを、実環境で確かめた。
    policy_exemption = {
      description = "ポリシーの割り当てとイニシアティブを読み、割り当てを適用除外の対象に指定する操作だけを持つ。"
      actions = [
        "Microsoft.Authorization/policyAssignments/exempt/action",
        "Microsoft.Authorization/policyAssignments/read",
        "Microsoft.Authorization/policySetDefinitions/read",
      ]
    }
    # アクティビティログの送り先に、運用ログのワークスペース（管理用サブスクリプション）を指定する。
    # ワークスペースの中のログは読めない。Azure の文書が、送り先に指定するための最小の組として挙げている 2 つ。
    log_destination = {
      description = "診断設定の送り先に、運用ログのワークスペースを指定するための操作だけを持つ。"
      actions = [
        "Microsoft.OperationalInsights/workspaces/read",
        "Microsoft.OperationalInsights/workspaces/sharedKeys/action",
      ]
    }
    # VNet のフローログの書き込み先に、運用ログのリソースグループのストレージを指定する（ADR-0041）。
    # Azure の文書が、書き込み先に指定するための組として挙げている 4 つ。ストレージは共有キーを禁止しているので、
    # キーではデータに触れない。Traffic Analytics が有効なときは、Azure がワークスペースのリソースグループに
    # 作るデータ収集ルールとデータ収集エンドポイントの操作も持つ。
    flow_log_destination = {
      description = "VNet のフローログの書き込み先にストレージを指定し、Traffic Analytics が有効なときは、そのデータ収集ルールとエンドポイントを作る操作だけを持つ。"
      actions = concat(
        [
          "Microsoft.Storage/storageAccounts/listAccountSas/action",
          "Microsoft.Storage/storageAccounts/listKeys/action",
          "Microsoft.Storage/storageAccounts/listServiceSas/action",
          "Microsoft.Storage/storageAccounts/read",
        ],
        module.config.toggles.traffic_analytics ? flatten([
          for type in ["dataCollectionEndpoints", "dataCollectionRules"] : [
            for operation in ["delete", "read", "write"] : "Microsoft.Insights/${type}/${operation}"
          ]
        ]) : [],
      )
    }
    # ポータルが、アドレスのプールの使用量と、プールに結び付いたリソース（VNet と予約）を読む。
    # Azure は、この 2 つを「操作」（POST）として扱うので、閲覧者では読めない。プールも割り当ても変えられない。
    portal_addresses = {
      description = "アドレスのプールの使用量と、プールに結び付いたリソースを読む操作だけを持つ。"
      actions = [
        "Microsoft.Network/networkManagers/ipamPools/getPoolUsage/action",
        "Microsoft.Network/networkManagers/ipamPools/listAssociatedResources/action",
      ]
    }
  }

  # ロールの割り当て先。CI 用の ID（名前は GitHub の環境と同じ）と、ポータルの ID（portal-app）。
  # 種まきが作った ID のうち、plan と bootstrap のロールは、種まきが割り当てる。
  principal_ids = merge(
    { for name, identity in azapi_resource.identity : name => identity.output.properties.principalId },
    { portal-app = data.azapi_resource.portal_identity.output.properties.principalId },
    {
      for name, identity in data.azapi_resource.seed_identity : name => identity.output.properties.principalId
      if !contains(["plan", "bootstrap"], name)
    },
  )

  # すべての CI 用の ID と、ポータルの ID。governance は、これらにロールを割り当てられない
  # （自分の権限も、ポータルの権限も広げられない）。
  cicd_principal_ids = sort(distinct(concat(
    [for identity in data.azapi_resource.seed_identity : identity.output.properties.principalId],
    values(local.principal_ids),
  )))

  # governance がロールを割り当て・削除できる相手と、ロールの範囲。
  # - 割り当て先は、サービスプリンシパル（ポリシーのマネージド ID）だけ。人やグループは不可
  # - ロールは、config/policy-roles.yaml にあるものだけ
  # - CI 用の ID には割り当てられない
  policy_assignee_rule = {
    for target in ["Request", "Resource"] : target => join(" AND ", [
      "@${target}[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {${join(", ", module.config.policy_role_ids)}}",
      "@${target}[Microsoft.Authorization/roleAssignments:PrincipalType] ForAnyOfAnyValues:StringEqualsIgnoreCase {'ServicePrincipal'}",
      "@${target}[Microsoft.Authorization/roleAssignments:PrincipalId] ForAnyOfAllValues:GuidNotEquals {${join(", ", local.cicd_principal_ids)}}",
    ])
  }
  policy_assignee_condition = join(" AND ", [
    "((!(ActionMatches{'Microsoft.Authorization/roleAssignments/write'})) OR (${local.policy_assignee_rule["Request"]}))",
    "((!(ActionMatches{'Microsoft.Authorization/roleAssignments/delete'})) OR (${local.policy_assignee_rule["Resource"]}))",
  ])

  # governance はポリシーだけを扱う。範囲は、種まきが作った最上位の管理グループの下だけ。
  # 管理グループの作成とサブスクリプションの配置は、bootstrap の ID が行う（stacks/management-groups）。
  governance_assignments = flatten([
    for key, scope in local.anchors : [
      { scope_key = key, scope = scope, role = "resource_policy_contributor", condition = null },
      { scope_key = key, scope = scope, role = "rbac_administrator", condition = local.policy_assignee_condition },
    ]
  ])

  # management は、管理用とセキュリティ用のサブスクリプションにリソースを作る。どちらでも所有者にする。
  # Defender for Cloud の「機密データの検出」は、有効にした ID の権限で、スキャン用の ID にロールを割り当てる。
  # 共同作成者では割り当てられず、設定は受け付けられるのに、機能は無効のままになる（docs/adr/ADR-0016）。
  # 予算は基盤用サブスクリプションのすべてに置くので、残りには、予算を扱えるロールだけを与える。
  # 管理グループの操作ログを送る診断設定のために、本番の階層に、監視の設定だけを扱えるロールを与える。
  management_assignments = concat(
    [
      for name, subscription_id in module.config.subscriptions : {
        scope_key = name
        scope     = "/subscriptions/${subscription_id}"
        role      = contains(["management", "security"], name) ? "owner" : "cost_management_contributor"
        condition = null
      }
    ],
    [{ scope_key = "root", scope = local.anchors["root"], role = "monitoring_contributor", condition = null }],
  )

  # connectivity は、接続用サブスクリプションにリソースを作る。所有者にするのは、management と同じ理由。
  # カスタムの Private DNS ゾーンの置き場所（専用のリソースグループ）で、vending に権限を渡すのにも使う
  # （stacks/connectivity/dns.tf）。渡すロールは plan の検査が、vending が使う人に割り当てられるロールは、
  # 接続のスタックが書く条件が絞る。vending のオブジェクト ID を、vending の ID から読む。
  # ネットワークの管理（AVNM）の範囲は本番の階層の全体。範囲に管理グループを指定するには、
  # その管理グループで仮想ネットワークに書き込める必要があるので、その操作だけのロールを与える。
  # 管理グループへのリソースプロバイダーの登録は、種まきが行う。
  # 接続用サブスクリプションのアクティビティログを、管理用サブスクリプションのワークスペースと、
  # Sentinel のワークスペース（セキュリティ用サブスクリプション。sentinel が有効なとき）へ送る。
  # ハブの VNet のフローログを、管理用サブスクリプションのストレージに書かせる（ADR-0041）。
  connectivity_assignments = [
    { scope_key = "connectivity", scope = "/subscriptions/${module.config.subscriptions.connectivity}", role = "owner", condition = null },
    { scope_key = "root", scope = local.anchors["root"], role = "network_manager_scope", condition = null },
    { scope_key = "management", scope = "/subscriptions/${module.config.subscriptions.management}", role = "log_destination", condition = null },
    { scope_key = "management", scope = "/subscriptions/${module.config.subscriptions.management}", role = "flow_log_destination", condition = null },
    { scope_key = "security", scope = "/subscriptions/${module.config.subscriptions.security}", role = "log_destination", condition = null },
    { scope_key = "vending", scope = "${local.control.cicd_identity_id_prefix}vending", role = "reader", condition = null },
  ]

  # vending は、払い出したサブスクリプションを本番の階層の管理グループに置き、払い出した VNet を
  # 接続用サブスクリプションの共有リソースに結び付け、払い出したサブスクリプションのアクティビティログを
  # 管理用サブスクリプションのワークスペースと、Sentinel のワークスペース（sentinel が有効なとき）へ送る。
  # 払い出した VNet のフローログを、管理用サブスクリプションのストレージに書かせる（ADR-0041）。定義に書いたポリシーの適用除外を作る。
  # 払い出しごとに、エージェントのプロジェクトを作り、その ID に、払い出したサブスクリプションの閲覧者を付ける
  # （所有者なので付けられる。docs/adr/ADR-0036）。
  # 払い出すサブスクリプションの所有者には、作成者としてなる（新しく作るとき）か、前もって人が割り当てる
  # （既存のものを使うとき）。ここでは与えない。
  # 予約の購入のある払い出しでは、購入用の ID に、予約の購入者のロールを付ける。そのために、
  # 購入用の ID だけを読める（オブジェクト ID を知るため。docs/adr/ADR-0037）。
  # 新しいサブスクリプションの請求先は、state のリソースグループのタグから読む（種まきが控える）。
  vending_assignments = [
    { scope_key = "root", scope = local.anchors["root"], role = "management_group_contributor", condition = null },
    { scope_key = "root", scope = local.anchors["root"], role = "policy_exemption", condition = null },
    { scope_key = "connectivity", scope = "/subscriptions/${module.config.subscriptions.connectivity}", role = "vending_network", condition = null },
    { scope_key = "management", scope = "/subscriptions/${module.config.subscriptions.management}", role = "log_destination", condition = null },
    { scope_key = "management", scope = "/subscriptions/${module.config.subscriptions.management}", role = "flow_log_destination", condition = null },
    { scope_key = "security", scope = "/subscriptions/${module.config.subscriptions.security}", role = "log_destination", condition = null },
    { scope_key = "foundry", scope = local.portal.foundry_id, role = "agent_projects", condition = null },
    { scope_key = "control", scope = local.control.resource_group_id, role = "reader", condition = null },
  ]

  # directory は、チームとアプリの登録（Entra ID）を作る（stacks/entra）。Graph の権限は種まきが与える。
  # Azure では、チームのグループの所有者にする 2 つの ID（自分とポータルの ID）のオブジェクト ID を読むだけ。
  entra_identity = local.stacks["entra"]
  directory_assignments = [
    { scope_key = local.entra_identity, scope = "${local.control.cicd_identity_id_prefix}${local.entra_identity}", role = "reader", condition = null },
    { scope_key = "portal-app", scope = local.portal.identity_id, role = "reader", condition = null },
  ]

  # portal は、ポータルの配布物をストレージに置き、Container App と定期通知のジョブを作り直す。
  # メールでも送る設定のときは、送信の窓口（Communication Services）も作る。
  # ポータルの置き場所（リソースグループ、ストレージ、Container Apps の環境）は、種まきが作る。
  # Container App にポータルの ID を持たせるには、その ID を「割り当てる」操作が要る。
  # エージェントのモデルとコンテンツフィルターを置く。配る前に、エージェントを評価する
  # （エージェントの版を作り、呼び出す。docs/adr/ADR-0036）。
  portal_assignments = [
    { scope_key = "portal", scope = local.portal.resource_group_id, role = "container_apps_contributor", condition = null },
    { scope_key = "portal", scope = local.portal.resource_group_id, role = "container_apps_jobs_contributor", condition = null },
    { scope_key = "portal", scope = local.portal.resource_group_id, role = "communication_owner", condition = null },
    { scope_key = "portal-app", scope = local.portal.identity_id, role = "managed_identity_operator", condition = null },
    { scope_key = "releases", scope = local.portal.releases_container_id, role = "storage_blob_data_contributor", condition = null },
    { scope_key = "foundry", scope = local.portal.foundry_id, role = "agent_models", condition = null },
    { scope_key = "foundry", scope = local.portal.foundry_id, role = "foundry_user", condition = null },
  ]

  # ポータルは、基盤（本番の階層）を読むだけ。変更は、申請を PR にして、パイプラインが行う。
  # 起動のときに、自分の配布物を読む。操作と申請の記録を、自分のテーブルに読み書きする。
  # GitHub App の秘密鍵を取り込み、その鍵で署名する（鍵は取り出せない）。
  # 常設部分用のサブスクリプションは階層の外にあるので、費用だけを読めるようにする（基盤の費用の配賦に入れる）。
  # 接続用のサブスクリプションでは、アドレスのプールの使用量も読む。
  # 定期通知のジョブを、基盤管理者の操作で起動する。定期通知のメールを送る。
  # どちらも、ジョブと送信の窓口を作る前に割り当てるので、範囲はポータルのリソースグループにする（中にあるのは 1 つずつ）。
  # エージェントの版を作り、呼び出す（docs/adr/ADR-0036）。
  portal_app_assignments = [
    { scope_key = "root", scope = local.anchors["root"], role = "reader", condition = null },
    { scope_key = "control-plane", scope = "/subscriptions/${module.config.control_plane.subscription_id}", role = "cost_management_reader", condition = null },
    { scope_key = "connectivity", scope = "/subscriptions/${module.config.subscriptions.connectivity}", role = "portal_addresses", condition = null },
    { scope_key = "releases", scope = local.portal.releases_container_id, role = "storage_blob_data_reader", condition = null },
    { scope_key = "records", scope = local.portal.records_table_id, role = "storage_table_data_contributor", condition = null },
    { scope_key = "vault", scope = local.portal.vault_id, role = "portal_signing", condition = null },
    { scope_key = "portal", scope = local.portal.resource_group_id, role = "container_apps_jobs_operator", condition = null },
    { scope_key = "portal", scope = local.portal.resource_group_id, role = "portal_mail", condition = null },
    { scope_key = "foundry", scope = local.portal.foundry_id, role = "foundry_user", condition = null },
  ]

  assignments = merge(
    {
      for item in local.governance_assignments :
      "governance/${item.scope_key}/${item.role}" => merge(item, { identity = "governance" })
    },
    {
      for item in local.management_assignments :
      "management/${item.scope_key}/${item.role}" => merge(item, { identity = "management" })
      if contains(keys(local.principal_ids), "management")
    },
    {
      for item in local.connectivity_assignments :
      "connectivity/${item.scope_key}/${item.role}" => merge(item, { identity = "connectivity" })
      if contains(local.identities, "connectivity")
    },
    {
      for item in local.vending_assignments :
      "vending/${item.scope_key}/${item.role}" => merge(item, { identity = "vending" })
      if contains(keys(local.principal_ids), "vending")
    },
    {
      for item in local.portal_assignments :
      "portal/${item.scope_key}/${item.role}" => merge(item, { identity = "portal" })
      if contains(local.identities, "portal")
    },
    {
      for item in local.directory_assignments :
      "${local.entra_identity}/${item.scope_key}/${item.role}" => merge(item, { identity = local.entra_identity })
    },
    {
      for item in local.portal_app_assignments :
      "portal-app/${item.scope_key}/${item.role}" => merge(item, { identity = "portal-app" })
    },
    # 各 ID は、自分が apply するスタックの state だけを書ける。
    # 種まきが作った ID（bootstrap）は、ストレージアカウント全体に同じロールを持つので、ここでは与えない。
    {
      for stack, identity in local.stacks :
      "${identity}/state-${stack}/storage_blob_data_contributor" => {
        identity = identity
        # コンテナーの ID は命名規則から組み立てる。plan の時点でスコープとロールが決まり、検査できる。
        scope     = "${local.state_containers_parent}/containers/${module.config.state_container_prefix}${stack}"
        role      = "storage_blob_data_contributor"
        condition = null
      } if contains(keys(local.principal_ids), identity)
    },
  )

  # ロール割り当ての名前（GUID）を決めるための名前空間。変えると、割り当てが作り直しになる。
  assignment_namespace = "0f3b4e0c-63b4-4b0e-9d8e-3f2f3d5b7c21"
}

resource "azapi_resource" "role_definition" {
  for_each = local.custom_roles

  type      = "Microsoft.Authorization/roleDefinitions@2022-04-01"
  parent_id = local.anchors["root"]
  name      = local.role[each.key]

  body = {
    properties = {
      roleName         = "${module.config.root_id}-${replace(each.key, "_", "-")}"
      description      = each.value.description
      type             = "CustomRole"
      assignableScopes = [local.anchors["root"]]
      permissions = [{
        actions        = each.value.actions
        notActions     = []
        dataActions    = []
        notDataActions = []
      }]
    }
  }
}

resource "azapi_resource" "role_assignment" {
  for_each = local.assignments

  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = each.value.scope
  name      = uuidv5(local.assignment_namespace, each.key)

  body = {
    properties = merge(
      {
        # サブスクリプションより下のスコープでは、Azure はサブスクリプションつきの ID を返す。同じ形で書く。
        roleDefinitionId = "${try(regex("^/subscriptions/[^/]+", each.value.scope), "")}/providers/Microsoft.Authorization/roleDefinitions/${local.role[each.value.role]}"
        principalId      = local.principal_ids[each.value.identity]
        principalType    = "ServicePrincipal"
      },
      each.value.condition == null ? {} : {
        condition        = each.value.condition
        conditionVersion = "2.0"
      },
    )
  }

  # 範囲が CI 用の ID のものもある（購入用の ID）。
  depends_on = [azapi_resource.state_container, azapi_resource.role_definition, azapi_resource.identity]

  # 割り当て先は更新できない。ID を作り直したときは、割り当ても作り直す。
  replace_triggers_refs = ["properties.principalId"]

  # 作ったばかりの ID やロールが、ロール割り当て側からまだ見えないことがある。
  retry = {
    error_message_regex = concat(module.config.retry.transport, ["PrincipalNotFound", "RoleDefinitionDoesNotExist"])
  }
}
