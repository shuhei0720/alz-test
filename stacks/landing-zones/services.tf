# 基盤が作るサービス。定義の services（docs/adr/ADR-0053-ai-service.md）。
#
# - 中身は modules/ai-service。ここでは、置く場所と、使うチームのグループ・アプリを決めて渡す
# - 会社で共有する一式も、この払い出しに専用の一式も、同じ形で作る（共有は shared: true。ポータルの申請の出し方だけが違う）
# - 廃止した払い出しでも、そのまま残す（中のデータを消さない）。消すのは、取り消したときだけ

locals {
  ai = try(local.definition.services.ai, null)

  # 置く先は、AI ワークロード用の VNet（ai: true）。1 つだけあることは、検査（alzkit.services）が確かめる。
  ai_region = local.ai == null ? null : one([for region, network in local.networks : region if network.ai])
  ai_short  = local.ai == null ? null : module.config.regions[local.ai_region].short_name

  ai_gateway  = local.ai != null && try(local.ai.gateway, true)
  ai_registry = local.ai != null && try(local.ai.registry, true)

  # 使うチーム。会社で共有するものは、チームの定義の ai（アプリは、そのチームのもの）。専用のものは、定義の users。
  # Python の alzkit.services.ai_users と同じ規則。
  ai_users = local.ai == null ? {} : try(local.ai.shared, false) ? {
    for team, found in module.config.teams : team => {
      monthly_limit_usd = found.ai.monthly_limit_usd
      callers           = [for app in try(found.ai.callers, []) : length(app) == 36 ? app : "${team}/${app}"]
      builders          = [for app in try(found.ai.builders, []) : length(app) == 36 ? app : "${team}/${app}"]
    } if try(found.ai, null) != null
    } : {
    for user in local.ai.users : user.team => {
      monthly_limit_usd = user.monthly_limit_usd
      callers           = try(user.callers, [])
      builders          = try(user.builders, [])
    }
  }

  vending_principal_id = one(data.azapi_resource.vending_identity[*].output.properties.principalId)

  ai_applications = [
    for reference in flatten([for user in values(local.ai_users) : concat(user.callers, user.builders)]) :
    reference if strcontains(reference, "/")
  ]

  # アプリの参照（<チーム>/<アプリ>）を、サービスプリンシパルのオブジェクト ID にする。オブジェクト ID は、そのまま使う。
  # まだ作っていないアプリ（同じ申請で足したアプリ）は、PR の plan では飛ばす（main.tf の access と同じ）。
  ai_principals = {
    for team, user in local.ai_users : team => {
      for kind in ["callers", "builders"] : kind => compact([
        for reference in user[kind] :
        strcontains(reference, "/") ? lookup(local.application_principals, reference, "") : reference
      ])
    }
  }

  # モデル。処理する場所は、Azure の配置の種類にする。どれも、使った分だけの課金。
  ai_models = local.ai == null ? {} : {
    for model in local.ai.models : model.name => {
      sku      = { global = "GlobalStandard", data-zone = "DataZoneStandard", region = "Standard" }[try(model.processing, "global")]
      capacity = try(model.capacity, 100)
    }
  }

  # モデルの枠（1 分あたりのトークン数の上限）。Azure の名前には「gpt-4.1」を「gpt4.1」と書くような違いがあるので、
  # ハイフンと大文字・小文字の違いを無視して比べる。
  ai_quotas = {
    for quota in try(data.azapi_resource_action.ai_quota[0].output.quotas, []) :
    lower(replace(quota.name, "-", "")) => quota...
  }
  # 枠が足りないモデル。もう置いてあるものは、後で枠が減っても使えるので、数えない。
  ai_short_of_quota = [
    for name, model in local.ai_models : name
    if anytrue([
      for quota in lookup(local.ai_quotas, lower(replace("OpenAI.${model.sku}.${name}", "-", "")), []) :
      quota.limit < model.capacity && quota.used < model.capacity
    ])
  ]

  # いま置けるもの。足りないときの案内に出す。
  ai_quotas_available = [
    for quota in flatten(values(local.ai_quotas)) : "${trimprefix(quota.name, "OpenAI.")}: ${quota.limit}"
    if quota.limit > 0 && !endswith(quota.name, "finetune") &&
    can(regex("^OpenAI\\.(GlobalStandard|DataZoneStandard|Standard)\\.", quota.name))
  ]

  # AI の入口に要る適用除外。AI のリソースグループだけに掛ける。定義の exemptions と同じように作る（exemptions.tf）。
  service_exemptions = local.ai_gateway ? [
    merge(module.config.ai_gateway_exemption, { resource_group = azapi_resource.ai_group[0].name })
  ] : []

  # ファイアウォールがあるとき、社内のどこからでも（ほかの払い出し、オンプレミス）、AI の入口に HTTPS でつなげるようにする。
  # 入口の名前だけに通す。だれが使えるかは、Entra ID のロールで決まる（鍵での接続は止めてある）。
  # プライベートエンドポイントへは、アプリケーションルールで通す（ファイアウォールが送信元を変換するので、戻りも同じ道を通る）。
  # エージェントが使う外のツールへは、定義に書いた接続先だけに通す（Foundry の側でも、同じ接続先だけを許す）。
  # Python の alzkit.naming.ai_service_rules と同じ名前。
  ai_tool_hosts = try(local.ai.tool_hosts, [])
  ai_service_rules = concat(
    [for ai in module.ai : {
      name        = "ai-endpoints"
      description = "AI の一式: 社内から、AI の入口につなぐ"
      type        = "application"
      protocols   = ["Https"]
      sources     = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]
      fqdns       = ai.endpoints
    }],
    [for hosts in [local.ai_tool_hosts] : {
      name        = "ai-tools"
      description = "AI の一式: エージェントが、外のツールにつなぐ"
      type        = "application"
      protocols   = ["Https"]
      fqdns       = hosts
    } if length(hosts) > 0],
  )
}

# このスタックを適用する ID（vending）のオブジェクト ID。いま動かしている ID（PR の plan では、読み取り専用の ID）ではなく、
# 名前で引く。サービスを作るには、作る ID に、保存先のロールや、容量の管理者の役目が要る。
data "azapi_resource" "vending_identity" {
  count = local.ai == null && local.data == null && local.databricks == null ? 0 : 1

  type                   = "Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30"
  resource_id            = "${module.config.control_plane.cicd_identity_id_prefix}vending"
  response_export_values = ["properties.clientId", "properties.principalId"]
}

# 枠は、サブスクリプションごとに Azure が決める。作ったばかりのサブスクリプションは、多くのモデルの枠が 0 のことがある
# （2026-12-27、実環境で確認）。枠がないと、モデルを置くところ（作り始めて 30 分ほど後）で止まるので、先に確かめる。
data "azapi_resource_action" "ai_quota" {
  count = local.ai == null ? 0 : 1

  type                   = "Microsoft.CognitiveServices/locations@2026-03-01"
  resource_id            = "${local.subscription}/providers/Microsoft.CognitiveServices/locations/${local.ai_region}"
  action                 = "usages"
  method                 = "GET"
  response_export_values = { quotas = "value[].{name: name.value, limit: limit, used: currentValue}" }

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready) }

  # 登録した直後の 10 秒ほどは、空の一覧が返る。新しい払い出しでは、VNet を作った後に読む。
  depends_on = [azapi_resource_action.provider, azapi_resource.network]
}

resource "azapi_resource" "ai_group" {
  count = local.ai == null ? 0 : 1

  type      = "Microsoft.Resources/resourceGroups@2025-04-01"
  parent_id = local.subscription
  name      = "rg-${var.name}-ai"
  location  = local.ai_region
  tags      = local.tags

  retry = { error_message_regex = concat(module.config.retry.transport, local.retry_not_ready) }

  lifecycle {
    precondition {
      condition     = length(local.ai_short_of_quota) == 0
      error_message = <<-EOT
        モデル ${join("、", local.ai_short_of_quota)} の枠（1 分あたりのトークン数）が、このサブスクリプションには足りません。
        作ったばかりのサブスクリプションは、枠の小さい段階から始まり、使った量と支払いの実績で、Azure が自動で上げます。
        AI の一式の「モデル」を、枠のあるものに変えるか、枠のある既存のサブスクリプションに払い出してください。
        いま枠のあるもの（配置の種類.モデル: 上限）: ${join("、", local.ai_quotas_available)}
      EOT
    }
  }

  depends_on = [azapi_resource_action.provider]
}

module "ai" {
  source = "../../modules/ai-service"
  count  = local.ai == null ? 0 : 1

  name              = var.name
  subscription      = local.subscription
  resource_group_id = azapi_resource.ai_group[0].id
  tenant_id         = module.config.tenant_id
  deployer          = { object_id = local.vending_principal_id, type = "ServicePrincipal" }
  location          = local.ai_region
  short_name        = local.ai_short
  tags              = local.tags

  subnet_ids = {
    for use, name in { agents = "snet-agents", endpoints = "snet-pe", gateway = "snet-gateway" } :
    use => azapi_resource.subnet["${local.ai_region}/${name}"].id
  }
  dns_zone_ids = {
    for zone in module.config.private_dns_zone_names :
    zone => "${local.resources.dns_resource_group_id}/providers/Microsoft.Network/privateDnsZones/${zone}"
  }

  models     = local.ai_models
  tool_hosts = local.ai_tool_hosts
  projects = {
    # まだ作っていないチーム（同じ申請で足したチーム）は、PR の plan では飛ばす。
    for team, user in local.ai_users : team => {
      display_name      = module.config.teams[team].display_name
      group_id          = local.team_groups[team]
      callers           = local.ai_principals[team].callers
      builders          = local.ai_principals[team].builders
      monthly_limit_usd = user.monthly_limit_usd
    } if contains(keys(local.team_groups), team)
  }
  registry = local.ai_registry
  gateway  = local.ai_gateway ? { contact = local.definition.owner } : null

  retry_errors = concat(module.config.retry.transport, local.retry_not_ready)

  # 名前を引けるようになり（ゾーンへのリンク）、適用除外が入ってから作る。
  depends_on = [
    azapi_resource.dns_link,
    azapi_resource.exemption,
    azapi_resource.subnet,
  ]
}
