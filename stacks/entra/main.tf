# チームとアプリの登録（Entra ID）。定義は config/teams/<名前>.yaml（docs/design/DES-008-teams.md）。
#
# - チームごとに、セキュリティグループを 1 つ作る。払い出しの定義の access で、このグループにロールを割り当てる
# - グループのメンバーは、ここでは扱わない。チームの管理者が、ポータルで足し引きする
#   （ポータルの ID は、グループの所有者なので、チームのグループだけを変えられる）
# - アプリの登録と、そのサービスプリンシパル、フェデレーション資格情報を作る。シークレットは作らない
#
# このスタックを apply する ID（directory）は、種まきが作り、Microsoft Graph の権限を与える。
# 自分で作ったグループとアプリしか変えられない（docs/adr/ADR-0038-teams-in-entra.md）。
# グループは消すとメンバーとロールの割り当てが失われるので、基盤を削除しても、ふだんは残す
# （config/stacks.yaml の destroy）。

module "config" {
  source     = "../../modules/config"
  config_dir = "${path.root}/../../config"
}

locals {
  names = module.config.entra_names
  teams = module.config.teams

  # このスタックを apply する ID の名前（config/stacks.yaml）。
  identity = one([for stack in module.config.stacks : stack.identity if stack.name == "entra"])

  applications = merge([
    for team, definition in local.teams : {
      for application in try(definition.applications, []) : "${team}/${application.name}" => {
        team         = team
        unique_name  = "${local.names.application_name_prefix}${team}-${application.name}"
        display_name = application.display_name
        web          = try(application.web_redirect_uris, [])
        spa          = try(application.spa_redirect_uris, [])
        credentials  = try(application.federated_credentials, [])
      }
    }
  ]...)

  # GitHub Actions は、環境で動くジョブに、この subject のトークンを出す。
  # 2026-07-15 以降に作ったリポジトリは、所有者とリポジトリの ID を含む形になる（定義に ID を書く）。
  credentials = merge([
    for key, application in local.applications : {
      for credential in application.credentials : "${key}/${credential.name}" => merge(
        { application = key, name = credential.name },
        can(credential.github) ? {
          issuer = "https://token.actions.githubusercontent.com"
          subject = can(credential.github.owner_id) ? join("", [
            "repo:${split("/", credential.github.repository)[0]}@${credential.github.owner_id}/",
            "${split("/", credential.github.repository)[1]}@${credential.github.repository_id}",
            ":environment:${credential.github.environment}",
          ]) : "repo:${credential.github.repository}:environment:${credential.github.environment}"
          description = "GitHub Actions（${credential.github.repository} の環境 ${credential.github.environment}）"
          } : {
          issuer      = "https://login.microsoftonline.com/${module.config.tenant_id}/v2.0"
          subject     = credential.managed_identity
          description = "マネージド ID（${credential.managed_identity}）"
        },
      )
    }
  ]...)

  directory_object = "https://graph.microsoft.com/v1.0/directoryObjects"

  # 削除済みの項目にあるアプリ（一意な名前 → オブジェクト ID）。
  deleted_applications = {
    for item in coalesce(data.msgraph_resource.deleted_applications.output.items, []) :
    item.unique_name => item.id
  }
}

# グループの所有者にする 2 つの ID。オブジェクト ID は、命名規則から決まる ID から読む。
# このスタックを動かす ID ではなく名前で読むので、plan（plan 用の ID）と apply で同じ値になる。
data "azapi_resource" "directory_identity" {
  type        = "Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30"
  resource_id = "${module.config.control_plane.cicd_identity_id_prefix}${local.identity}"

  response_export_values = ["properties.principalId"]
}

data "azapi_resource" "portal_identity" {
  type        = "Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30"
  resource_id = module.config.portal.identity_id

  response_export_values = ["properties.principalId"]
}

# チームの管理者（UPN か、オブジェクト ID）のうち、テナントにいる人。いない人がいれば、plan が失敗する（下の precondition）。
# オブジェクト ID も、UPN と両方で探す。ID だけで探すと、いない人のときに Graph が 404 を返し、誰のことか分からずに止まる。
data "msgraph_resource" "admins" {
  for_each = local.teams

  url = "users"
  query_parameters = {
    "$filter" = [join(" or ", concat(
      [for admin in each.value.admins : "userPrincipalName eq '${admin}'"],
      [for admin in each.value.admins : "id eq '${admin}'" if !strcontains(admin, "@")],
    ))]
    "$select" = ["id,userPrincipalName"]
  }
  response_export_values = { names = "value[].[id, userPrincipalName][]" }
}

# --- チーム -------------------------------------------------------------------

# 作るときにだけ、所有者を付ける（このスタックの ID と、ポータルの ID）。
# Graph は、作った後の所有者の変更を、この形（owners@odata.bind）では受け付けない。
# 名前は命名規則で決まり、変わらない。説明は、下の team_properties が保つ。
resource "msgraph_resource" "team" {
  for_each = local.teams

  url = "groups"
  body = {
    displayName     = "${local.names.team_group_prefix}${each.key}"
    uniqueName      = "${local.names.team_group_prefix}${each.key}"
    mailNickname    = "${local.names.team_group_prefix}${each.key}"
    description     = each.value.display_name
    mailEnabled     = false
    securityEnabled = true
    "owners@odata.bind" = [
      "${local.directory_object}/${data.azapi_resource.directory_identity.output.properties.principalId}",
      "${local.directory_object}/${data.azapi_resource.portal_identity.output.properties.principalId}",
    ]
  }

  read_query_parameters = { "$select" = ["displayName,description,mailNickname,mailEnabled,securityEnabled"] }

  # テナントへの書き込みが重なると、Graph が一時的に断る。
  retry = { error_message_regex = concat(module.config.retry.transport, ["concurrent requests"]) }

  lifecycle {
    ignore_changes = [body]

    precondition {
      condition = length(setsubtract(
        [for admin in each.value.admins : lower(admin)],
        [for name in try(data.msgraph_resource.admins[each.key].output.names, []) : lower(name)],
      )) == 0
      error_message = "チーム ${each.key} の管理者に、テナントにいない人がいます: ${join(", ", setsubtract(
        [for admin in each.value.admins : lower(admin)],
        [for name in try(data.msgraph_resource.admins[each.key].output.names, []) : lower(name)],
      ))}"
    }
  }
}

# 名前と説明を、定義どおりに保つ（Entra 管理センターで変えても、戻す）。
resource "msgraph_update_resource" "team_properties" {
  for_each = local.teams

  # 一意な名前で指す。plan の時点で URL が決まる。
  url = "groups(uniqueName='${local.names.team_group_prefix}${each.key}')"
  body = {
    displayName = "${local.names.team_group_prefix}${each.key}"
    description = each.value.display_name
  }

  read_query_parameters = { "$select" = ["displayName,description"] }

  # 作った直後は、所有者であることが Graph の全体に伝わっておらず、変更が断られる（30 秒ほど）。
  retry = { error_message_regex = concat(module.config.retry.transport, ["concurrent requests", "Authorization_RequestDenied"]) }

  timeouts {
    create = "10m"
    update = "10m"
  }

  depends_on = [msgraph_resource.team]
}

# --- アプリの登録 ---------------------------------------------------------------

# 消したアプリは、30 日間「削除済みの項目」に残り、その間は同じ一意な名前で作れない。
data "msgraph_resource" "deleted_applications" {
  url = "directory/deletedItems/microsoft.graph.application"
  query_parameters = {
    "$filter" = ["startswith(uniqueName,'${local.names.application_name_prefix}')"]
    "$select" = ["id,uniqueName"]
    "$top"    = ["999"]
  }
  response_export_values = { items = "value[].{id: id, unique_name: uniqueName}" }
}

# アプリを作る前の片付け。作るときに一度だけ動き、その後は何もしない。
# 定義から外したアプリを定義に戻すと、削除済みの項目に同じ名前のアプリが残っているので、完全に消す
# （復元はしないので、アプリケーション ID は新しくなる）。残っていなければ、削除済みの項目を読むだけ。
resource "msgraph_resource_action" "purge_deleted_application" {
  for_each = local.applications

  resource_url = try(
    "directory/deletedItems/${local.deleted_applications[each.value.unique_name]}",
    data.msgraph_resource.deleted_applications.url,
  )
  method = contains(keys(local.deleted_applications), each.value.unique_name) ? "DELETE" : "GET"

  retry = { error_message_regex = concat(module.config.retry.transport, ["concurrent requests"]) }

  lifecycle {
    ignore_changes = [resource_url, method]
  }
}

# 所有者は、このスタックの ID だけ（作った ID が所有者になる）。チームの人は、シークレットを足せない。
resource "msgraph_resource" "application" {
  for_each = local.applications

  url = "applications"
  body = {
    uniqueName     = each.value.unique_name
    displayName    = each.value.display_name
    signInAudience = "AzureADMyOrg"
    tags           = ["${local.names.team_group_prefix}${each.value.team}"]
    notes          = "チーム ${each.value.team} のアプリ。基盤（config/teams/${each.value.team}.yaml）が管理する。変えるときは、ポータルで申請する。"
    web = {
      redirectUris = each.value.web
      implicitGrantSettings = {
        enableIdTokenIssuance     = false
        enableAccessTokenIssuance = false
      }
    }
    spa = {
      redirectUris = each.value.spa
    }
  }

  response_export_values = { app_id = "appId" }

  retry = { error_message_regex = concat(module.config.retry.transport, ["concurrent requests"]) }

  depends_on = [msgraph_resource_action.purge_deleted_application]
}

# サインインに使うには、サービスプリンシパル（エンタープライズアプリケーション）が要る。
# 中身はアプリの ID だけ。アプリを作り直したときだけ、作り直す。
resource "msgraph_resource" "service_principal" {
  for_each = local.applications

  url  = "servicePrincipals"
  body = { appId = msgraph_resource.application[each.key].output.app_id }

  # 作ったばかりのアプリが、まだ見えないことがある。
  retry = { error_message_regex = concat(module.config.retry.transport, ["concurrent requests", "does not reference a valid application object"]) }

  lifecycle {
    ignore_changes       = [body]
    replace_triggered_by = [msgraph_resource.application[each.key].id]
  }
}

# アプリの一意な名前で指す。plan の時点で URL が決まる。
resource "msgraph_resource" "federated_credential" {
  for_each = local.credentials

  url = "applications(uniqueName='${local.applications[each.value.application].unique_name}')/federatedIdentityCredentials"
  body = {
    name        = each.value.name
    issuer      = each.value.issuer
    subject     = each.value.subject
    description = each.value.description
    audiences   = ["api://AzureADTokenExchange"]
  }

  # 同じアプリに同時に足すと、まれに「同じ値のプロパティがある」と断られる（やり直せば通る）。
  # 本当の重複は、定義の検査（alzkit validate）が先に止める。
  retry = { error_message_regex = concat(module.config.retry.transport, ["concurrent requests", "property with duplicate values"]) }

  timeouts {
    create = "5m"
  }

  depends_on = [msgraph_resource.application]
}
