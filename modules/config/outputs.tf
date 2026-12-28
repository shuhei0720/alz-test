output "root_id" {
  description = "最上位の管理グループ ID。リソース名の接頭辞にも使う。"
  value       = local.platform.root_id
}

output "tenant_id" {
  description = "テナント ID。"
  value       = local.platform.tenant_id
}

output "subscriptions" {
  description = "基盤のサブスクリプション ID（management / connectivity / security。あれば identity も）。"
  value       = local.platform.subscriptions
}

output "control_plane" {
  description = "常設部分（ポータル、state、CI 用の ID）の置き場所と、そこに置くリソースの名前。"
  value = {
    subscription_id            = local.control_plane_subscription_id
    location                   = one(local.primary_regions)
    resource_group_name        = local.control_plane_resource_group
    resource_group_id          = local.control_plane_resource_group_id
    state_storage_account_name = local.state_storage_account
    state_storage_account_id = join("/", [
      local.control_plane_resource_group_id,
      "providers/Microsoft.Storage/storageAccounts", local.state_storage_account,
    ])
    cicd_identity_id_prefix = join("/", [
      local.control_plane_resource_group_id,
      "providers/Microsoft.ManagedIdentity/userAssignedIdentities", "id-${local.root_id}-cicd-",
    ])
  }
}

output "seed" {
  description = "種まきの結果（plan_client_id、portal_client_id、portal_hostname）。種まきがまだなら、空。"
  value       = local.seed
}

output "portal" {
  description = "ポータルのリソースの置き場所と名前。命名規則から決まるので、リソースがまだなくても参照できる。"
  value = {
    resource_group_name     = local.portal_resource_group
    resource_group_id       = local.portal_resource_group_id
    storage_account_name    = local.portal_storage_account
    storage_account_id      = local.portal_storage_account_id
    releases_container_name = local.portal_releases_container
    releases_container_id   = "${local.portal_storage_account_id}/blobServices/default/containers/${local.portal_releases_container}"
    environment_name        = local.portal_environment
    environment_id          = "${local.portal_resource_group_id}/providers/Microsoft.App/managedEnvironments/${local.portal_environment}"
    app_name                = local.portal_app
    app_id                  = "${local.portal_resource_group_id}/providers/Microsoft.App/containerApps/${local.portal_app}"
    # ポータルが Azure を読むのに使う ID。CI 用の ID と同じ場所に、bootstrap が作る。
    identity_name = local.portal_identity
    identity_id = join("/", [
      local.control_plane_resource_group_id,
      "providers/Microsoft.ManagedIdentity/userAssignedIdentities", local.portal_identity,
    ])
    # サインイン用のアプリ登録の、テナントの中で一意な名前。
    registration_name = "${local.root_id}-portal"
    # ポータルの記録（操作、申請）を置くテーブル。
    records_table_name = local.portal_records_table
    records_table_id   = "${local.portal_storage_account_id}/tableServices/default/tables/${local.portal_records_table}"
    tables_uri         = "https://${local.portal_storage_account}.table.core.windows.net"
    # GitHub App の秘密鍵を置くキーコンテナー。鍵は取り出せない。ポータルは、署名だけを依頼する。
    vault_name = local.portal_vault
    vault_id   = "${local.portal_resource_group_id}/providers/Microsoft.KeyVault/vaults/${local.portal_vault}"
    vault_uri  = "https://${local.portal_vault}.vault.azure.net"
    # 上の鍵の取り込みと署名だけができるロール。種まきが、常設部分のサブスクリプションに作る。
    signing_role_name = local.portal_signing_role
    signing_role_id = join("/", [
      "/subscriptions", local.control_plane_subscription_id,
      "providers/Microsoft.Authorization/roleDefinitions",
      uuidv5("url", "${local.portal_resource_group_id}/${local.portal_signing_role}"),
    ])
    # 定期通知のメールを送るだけのロール。種まきが、常設部分のサブスクリプションに作る。
    mail_role_name = local.portal_mail_role
    mail_role_id = join("/", [
      "/subscriptions", local.control_plane_subscription_id,
      "providers/Microsoft.Authorization/roleDefinitions",
      uuidv5("url", "${local.portal_resource_group_id}/${local.portal_mail_role}"),
    ])
    # 定期通知のジョブ。
    notify_job_name = local.portal_notify_job
    notify_job_id   = "${local.portal_resource_group_id}/providers/Microsoft.App/jobs/${local.portal_notify_job}"
    # 定期通知をメールでも送るときに作る、メールの送信元と送信の窓口。
    email_service_name = local.portal_email_service
    email_service_id   = "${local.portal_communication_provider}/emailServices/${local.portal_email_service}"
    communication_name = local.portal_communication
    communication_id   = "${local.portal_communication_provider}/communicationServices/${local.portal_communication}"
    # エージェントの置き場所（Foundry のリソース）。種まきが作る。
    foundry_name     = local.portal_foundry
    foundry_id       = "${local.portal_resource_group_id}/providers/Microsoft.CognitiveServices/accounts/${local.portal_foundry}"
    foundry_endpoint = "https://${local.portal_foundry}.services.ai.azure.com"
    # 払い出しごとのプロジェクトを作るロールと、モデルとコンテンツフィルターを置くロール。種まきが作る。
    agent_projects_role_name = local.portal_agent_projects
    agent_projects_role_id = join("/", [
      "/subscriptions", local.control_plane_subscription_id,
      "providers/Microsoft.Authorization/roleDefinitions",
      uuidv5("url", "${local.portal_resource_group_id}/${local.portal_agent_projects}"),
    ])
    agent_models_role_name = local.portal_agent_models
    agent_models_role_id = join("/", [
      "/subscriptions", local.control_plane_subscription_id,
      "providers/Microsoft.Authorization/roleDefinitions",
      uuidv5("url", "${local.portal_resource_group_id}/${local.portal_agent_models}"),
    ])
    # 払い出しごとのプロジェクトの名前は、これに払い出しの名前を続けたもの。払い出しのスタックが作る。
    agent_project_prefix = "lz-"
  }
}

output "ai_models" {
  description = "払い出したサブスクリプションで、Foundry に置いてよいモデル（発行元と、モデルの ID）。両方とも空なら、制限しない。"
  value       = local.ai_models
}

output "notifications" {
  description = "定期通知の設定（頻度、重要と定めたポリシー、メールでも送るか）と、ジョブを動かす時刻（cron、協定世界時）。"
  value       = local.notifications
}

output "oidc_subject_prefix" {
  description = "GitHub Actions の OIDC トークンの subject のうち、環境名の手前まで。後ろに GitHub の環境名を付けて使う。"
  value = join("", [
    "repo:${local.github.owner}@${local.github.owner_id}/",
    "${local.github.repository}@${local.github.repository_id}:environment:",
  ])
}

output "oidc_main_only" {
  description = "変更用の ID が受け付ける OIDC トークンの条件のうち、subject のほか。main の内容で動く apply のジョブだけに絞る。"
  value = join(" and ", [
    "claims['repository_id'] eq '${local.github.repository_id}'",
    "claims['job_workflow_ref'] eq '${local.github.owner}/${local.github.repository}/.github/workflows/terraform.yaml@refs/heads/main'",
  ])
}

output "oidc_evaluation_only" {
  description = "ポータルの ID が、エージェントの評価のために受け付ける OIDC トークンの条件のうち、subject のほか。main の内容で動く評価のジョブだけに絞る。"
  value = join(" and ", [
    "claims['repository_id'] eq '${local.github.repository_id}'",
    "claims['job_workflow_ref'] eq '${local.github.owner}/${local.github.repository}/.github/workflows/agents.yaml@refs/heads/main'",
  ])
}

output "hierarchies" {
  description = "管理グループの階層。root は本番、canary は検証用。groups は、最上位の下に作る管理グループ（キーは名前）。"
  value       = local.hierarchies
}

output "platform_resources" {
  description = "基盤のリソースの名前と ID。命名規則から決まるので、リソースがまだなくても参照できる。"
  value       = local.platform_resources
}

output "state_container_prefix" {
  description = "state を置くコンテナーの名前の接頭辞。後ろにスタック名を付けて使う。"
  value       = "tfstate-"
}

output "stacks" {
  description = "スタックの一覧（name、identity、layer、resource_types、resource_providers）。デプロイする順に並んでいる。"
  value       = local.stacks
}

output "policy_role_ids" {
  description = "ポリシーのマネージド ID に割り当ててよいロール定義の ID（GUID）。"
  value       = local.policy_role_ids
}

output "custom_role_ids" {
  description = "bootstrap スタックが作るロールの ID（GUID）。キーは stacks/bootstrap/roles.tf の custom_roles と同じ。"
  value       = local.custom_role_ids
}

output "benchmark" {
  description = "MCSB の割り当て（最上位の管理グループ）。版 => assignment（割り当ての名前）と initiative（イニシアティブの GUID）。"
  value       = local.benchmark
}

output "benchmark_exemptions" {
  description = "MCSB から基盤全体で除外するポリシー（config/policy.yaml のうち、いまの切り替え項目で効くものと、config/settings.yaml のもの）。"
  value       = local.benchmark_exemptions
}

output "excluded_policy_assignments" {
  description = "割り当てないポリシーの割り当て名（config/policy.yaml）。この基盤では使わないものと、切り替え項目が無効のもの。"
  value       = local.excluded_policy_assignments
}

output "defender_plans" {
  description = "Defender for Cloud のプラン。設定での名前 => Azure での名前（name）、種類（sub_plan）、拡張機能の有効・無効（extensions）。"
  value       = local.defender_plans
}

output "regions" {
  description = "リージョンごとの役割、短縮名、アドレスの範囲。"
  value       = local.regions
}

output "hub_network" {
  description = "ハブのサブネットの位置（subnet_layout）と、ファイアウォールのプライベート IP が AzureFirewallSubnet の何番目のアドレスか（firewall_host。先頭の 4 つは Azure が予約するので、その次）。"
  value = {
    subnet_layout = local.hub_subnet_layout
    firewall_host = 4
  }
}

output "ai_network" {
  description = "AI ワークロード用の VNet の大きさの上限（max_size）と、基盤が先に作るサブネット（subnets）。"
  value       = local.ai_network
}

output "ai_gateway_exemption" {
  description = "AI の一式の、AI の入口（API Management）に要る適用除外。払い出しの定義の exemptions の 1 件と同じ形。"
  value       = local.ai_gateway_exemption
}

output "primary_region" {
  description = "primary のリージョン名。"
  value       = one(local.primary_regions)
}

output "toggles" {
  description = "切り替え項目の値（選択中のプロファイル）。"
  value       = local.toggles
}

output "hub_gateway" {
  description = "ハブにゲートウェイ（ExpressRoute か VPN）を置くか。スポークから使わせるかも、これで決まる。"
  value       = local.toggles.expressroute_gateway || local.toggles.vpn_gateway
}

locals {
  retry_on_write = "(?s)^(PUT|POST|PATCH) .*"
  # 登録したばかりのリソースプロバイダーが、行き渡るまでに返すエラー。
  # 1 つ目は、Azure Resource Manager が、登録を頼む前に返す。
  # 2 つ目からは、登録を頼んだ直後に、その先のサービスが、まだ登録を知らないときに返す
  # （2026-12-24 に実物で採った。ネットワークは `SubscriptionNotRegistered`「Subscription … is not registered
  # with NRP」、Private DNS ゾーンは `BadRequest`「The subscription state 'Unregistered' is invalid」、
  # ストレージは `SubscriptionStateForbidden`「Operation is forbidden for subscription in Unregistered state」。
  # ストレージのエラーは、登録を一度外したサブスクリプションで出た。どれも、数秒から 30 秒ほどで通った）。
  # 止められたサブスクリプション（Disabled など）は待たない。状態の名前まで見る。
  retry_registering = [
    "MissingSubscriptionRegistration",
    "SubscriptionNotRegistered",
    "The subscription state '[A-Za-z]+' is invalid",
    "forbidden for subscription in Unregistered state",
  ]
  # 通信のエラー（接続のリセット、切断、時間切れなど）の文面。
  # 1 つ目は、応答が返る前に切れたとき。
  # `Get "https://management.azure.com/…": read tcp …: read: connection reset by peer` の形になる。
  # 2 つ目からは、応答の本文を受け取っている途中で切れたとき。Go の通信のエラーの文面が、そのまま出る
  # （`read tcp …: read: connection reset by peer`、`unexpected EOF`、HTTP/2 のエラー）。
  # どれも、応答が返ったときの文面（`GET https://…` で始まる）には、当たらない。
  retry_transport = [
    "(Delete|Get|Head|Patch|Post|Put) \"https://[^\"]+\": ",
    "^(read|write) tcp [^ ]+: ",
    "^unexpected EOF$",
    "^http2: ",
    "^stream error: ",
  ]
}

output "retry" {
  description = "待ってやり直すエラー（azapi の retry.error_message_regex）のうち、スタックの間で同じものを使うもの。"
  value = {
    # 「見つからない」を待つのは、書き込み（PUT、POST、PATCH）のときだけにする、正規表現の前置き。
    # エラーの文面は、メソッドで始まる（例: `PUT https://management.azure.com/…`）。
    # 読み取り（GET）でも待つと、手で消されたものを、plan が時間切れ（5 分）まで待って失敗し、
    # 作り直せない（実環境で確認）。作った直後の読み取りは、azapi が自分で待つか、待たずに失敗したときは、
    # パイプラインが続きからやり直す（src/alzkit/reapply.py）。
    # plan の読み取りは、state に保存済みの設定を使う。ここを変えても、効くのは次の apply の後から。
    # ないものを読んだときに返るコードのうち、ResourceGroupNotFound、PolicyDefinitionNotFound、
    # PolicySetDefinitionNotFound は、必ずこれを前に付ける（tests/unit/test_terraform_retry.py が確かめる）。
    # Private DNS ゾーンの ResourceNotFound だけは、付けない（作成の完了を待つ途中の読み取りで要る）。
    on_write = local.retry_on_write
    # 通信のエラーは、いつもやり直す。azapi と msgraph の retry に書く error_message_regex には、必ず
    # これを入れる（tests/unit/test_terraform_retry.py が確かめる）。
    # azapi は、retry を書いたリソースでは、ここに書いたエラーと、混雑の応答（408、429、5xx）しか
    # やり直さない。retry を書かなければやり直す通信のエラーも、書くとやり直さなくなる
    # （azapi 2.14.0 で確認。2026-12-23 に、plan の読み取りが接続のリセット 1 回で失敗した）。
    # 待つのは、リソースの timeouts まで（読み取りは 5 分）。
    # 本文の途中で切れたときにやり直せるのは、GET、PUT、DELETE だけ（POST と PATCH は、azapi が使う
    # azcore が、やり直せないエラーとして扱う）。HTTP/2 の文面は、Go のソースから取った（手元では
    # 再現していない）。
    # msgraph（0.6.0）は、応答の前に切れたときは、retry を書いても自分でやり直す。本文の途中で切れた
    # ときは、azapi と同じで、ここに書いたエラーしかやり直さない（ソースで確認）。
    transport = local.retry_transport
    # 作ったばかりのリソースグループや、登録したばかりのリソースプロバイダーは、反映されるまで少し時間がかかる。
    not_ready = concat(local.retry_registering, ["${local.retry_on_write}ResourceGroupNotFound"])
    # ファイアウォールのポリシーとルールのまとまりは、同時に 1 つしか変えられない（接続のスタックと、払い出しごとのルール）。
    # 断り方は、変えるときと消すとき、親が変わる途中か自分が変わる途中かで違う（2026-12-28 に、重ねて消して確認）。
    policy_busy = ["FirewallPolicy(RuleCollectionGroup)?(Update|Delete)NotAllowed", "AnotherOperationInProgress"]
    # 子（ARM が一覧に持つ、location のある種類）を消した直後に親を消すと、少しの間「子が残っている」と
    # 断られる（2026-12-28 に、DNS Private Resolver で確認。入口を消してから 2 秒後）。待ってやり直す。
    # azapi の子を持つ親には、必ずこれを入れる（tests/unit/test_terraform_retry.py が確かめる）。
    children = ["CannotDeleteResource"]
  }
}

output "budget_notifications" {
  description = "予算の通知の条件。基盤用と常設部分のサブスクリプションの予算で同じものを使う。"
  value = {
    # 月末の見込みが予算を超える。
    forecast-100 = { type = "Forecasted", threshold = 100 }
    # 実際の費用が予算の 80%、100% を超えた。
    actual-80  = { type = "Actual", threshold = 80 }
    actual-100 = { type = "Actual", threshold = 100 }
  }
}

output "control_plane_budget" {
  description = "常設部分のサブスクリプションの、1 か月の予算（請求の通貨）。書いていなければ null（作らない）。"
  value       = try(local.platform.budgets.control_plane, null)
}

output "budgets" {
  description = "基盤用サブスクリプションごとの、1 か月の予算（請求の通貨）。常設部分のものは control_plane_budget。"
  value       = { for name, amount in local.platform.budgets : name => amount if name != "control_plane" }
}

output "logging" {
  description = "運用ログ用のワークスペースの設定（config/logging.yaml）。"
  value       = local.logging
}

output "arm_mcp" {
  description = "Azure Resource Manager の MCP サーバー。エージェントが、プロジェクトのマネージド ID で Azure を読む（ADR-0036）。"
  value = {
    url      = "https://mcp.management.azure.com"
    app_id   = "22bfbae3-f4e7-485f-be43-8cee15065084"
    audience = "api://22bfbae3-f4e7-485f-be43-8cee15065084"
    # プロジェクトの中の接続の名前。
    connection = "arm-mcp"
  }
}

output "agents" {
  description = "エージェントのモデル（名前、版、処理量の上限、単価）、エージェントごとのモデル、1 回の回答の上限（config/agents.yaml）。"
  value       = local.agents
}

output "contacts" {
  description = "通知先のメールアドレス。"
  value       = local.platform.contacts
}

output "tags" {
  description = "全リソースに付ける共通タグ。"
  value       = local.platform.tags
}

output "private_dns_zone_names" {
  description = "Private Link 用の Private DNS ゾーンの名前。platform_resources の dns_resource_group_id に置く。"
  value       = local.private_dns_zone_names
}

output "landing_zones" {
  description = "払い出しの定義（config/landing-zones/<名前>.yaml の中身）。キーは払い出しの名前。"
  value       = local.landing_zones
}

output "teams" {
  description = "チームの定義（config/teams/<名前>.yaml の中身）。キーはチームの名前。"
  value       = local.teams
}

output "entra_names" {
  description = "チームの Entra ID のオブジェクトの名前の頭。グループは <team_group_prefix><チーム>、アプリの登録の一意の名前は <application_name_prefix><チーム>-<アプリ>。"
  value = {
    team_group_prefix       = local.team_group_prefix
    application_name_prefix = local.application_name_prefix
  }
}

output "firewall_rules" {
  description = "ファイアウォールの共通ルール（config/settings.yaml の firewall_rules）。形は schemas/firewall-rules.schema.json。"
  value       = try(local.platform.firewall_rules, [])
}

output "dns_forwarding_rules" {
  description = "DNS Private Resolver の転送ルール（config/settings.yaml の dns_forwarding_rules）。"
  value       = try(local.platform.dns_forwarding_rules, [])
}
