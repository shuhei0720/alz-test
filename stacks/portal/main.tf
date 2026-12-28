# セルフサービスポータル。常設部分に置く（基盤を削除しても残す）。基盤がなくても動く。
#
# - Container App。コンテナーイメージを作らず、Microsoft が配っている Python のイメージを使う。
#   アプリは、起動のときにストレージから読む（docs/adr/ADR-0032-portal-release-without-registry.md）
# - サインインの設定（Container Apps の組み込み認証）
# - 定期通知のジョブ（Container Apps のジョブ）。アプリと同じ配布物で、`python -m alzportal notify` を実行する
# - 定期通知をメールでも送る設定のときは、メールの送信元と送信の窓口（Communication Services）
# - エージェントのモデルと、そのコンテンツフィルター（config/agents.yaml、docs/adr/ADR-0036）
#
# 置き場所（リソースグループ、ストレージ、Container Apps の環境）とサインイン用のアプリ登録は種まきが、
# ID と権限は bootstrap スタックが作る。このスタックは、それらを命名規則から決まる ID で参照する。

module "config" {
  source     = "../../modules/config"
  config_dir = "${path.root}/../../config"
}

locals {
  portal        = module.config.portal
  seed          = module.config.seed
  notifications = module.config.notifications
  agents        = module.config.agents

  # Python の版は、配布物を作るときの版（src/alzkit/release.py の PYTHON_VERSION）と合わせる。
  # 版の末尾（修正の番号）は固定しない。OS と Python の修正は、次の起動から入る。
  image = "mcr.microsoft.com/azurelinux/base/python:3.12"
  port  = 8000

  # 種まきがまだ、またはポータルに対応する前の種まきのままだと、ない。
  client_id = try(local.seed.portal_client_id, null)

  # アプリとジョブに渡す環境変数。メールでも送るときは、送信の窓口と差出人も渡す。
  env = concat(
    [
      { name = "ALZPORTAL_IDENTITY", value = local.portal.identity_id },
      {
        name  = "ALZPORTAL_RELEASE_URL"
        value = "https://${local.portal.storage_account_name}.blob.core.windows.net/${local.portal.releases_container_name}/${var.release}.tar.gz"
      },
      # エージェントの置き場所。モデルとプロジェクトの名前は、設定と命名規則から、ポータルが決める。
      { name = "ALZPORTAL_FOUNDRY_ENDPOINT", value = local.portal.foundry_endpoint },
    ],
    local.notifications.email ? [
      { name = "ALZPORTAL_MAIL_ENDPOINT", value = "https://${azapi_resource.communication[0].output.properties.hostName}" },
      { name = "ALZPORTAL_MAIL_SENDER", value = "DoNotReply@${azapi_resource.email_domain[0].output.properties.mailFromSenderDomain}" },
    ] : [],
  )

  # メールの記録を置く地域（Communication Services の dataLocation）。主リージョンの国や地域に合わせる。
  # 一覧にない地域は United States。
  data_locations = {
    japan  = "Japan", korea = "Korea", australia = "Australia", india = "India", eastasia = "Asia Pacific",
    uk     = "UK", france = "France", germany = "Germany", switzerland = "Switzerland", norway = "Norway",
    europe = "Europe", sweden = "Europe", canada = "Canada", brazil = "Brazil", uae = "UAE", southafrica = "Africa",
  }
  data_location = try(
    [for key, location in local.data_locations : location if strcontains(module.config.primary_region, key)][0],
    "United States",
  )
}

resource "azapi_resource" "app" {
  type      = "Microsoft.App/containerApps@2026-07-01"
  parent_id = local.portal.resource_group_id
  name      = local.portal.app_name
  location  = module.config.control_plane.location
  tags      = module.config.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [local.portal.identity_id]
  }

  body = {
    properties = {
      environmentId       = local.portal.environment_id
      workloadProfileName = "Consumption"
      configuration = {
        # 新しい配布物に替えたら、古いリビジョンは止める。
        activeRevisionsMode = "Single"
        ingress = {
          external      = true
          targetPort    = local.port
          transport     = "auto"
          allowInsecure = false
          traffic       = [{ latestRevision = true, weight = 100 }]
        }
      }
      template = {
        containers = [{
          name  = "portal"
          image = local.image
          # 配布物を読んで展開し、アプリを起動する。
          command   = ["python3", "-c", file("${path.module}/start.py")]
          env       = concat(local.env, [{ name = "PORT", value = tostring(local.port) }])
          resources = { cpu = 0.5, memory = "1Gi" }
        }]
        # アクセスがなければ 0 まで縮小する。使っていない間は、費用がかからない。
        # レプリカは 1 つまで。ポータルは、起動の重なりを防ぐロックや、覚えている答えを、プロセスの
        # 中に持つ。2 つに増えると、同じ操作を 2 回起動できてしまう（docs/design/DES-007-portal.md）。
        scale = { minReplicas = 0, maxReplicas = 1 }
      }
    }
  }

  response_export_values = ["properties.configuration.ingress.fqdn"]

  # このスタックの ID へのロールの割り当て（bootstrap スタック）は、効くまでに数分かかることがある。
  retry = {
    error_message_regex = concat(module.config.retry.transport, ["AuthorizationFailed", "LinkedAuthorizationFailed"])
  }

  timeouts {
    create = "20m"
    update = "20m"
  }

  lifecycle {
    precondition {
      condition     = local.client_id != null
      error_message = "config/seed.yaml に portal_client_id がない。種まき（uv run alzkit seed apply）を実行して、結果をコミットする。"
    }
    # サインイン用のアプリ登録には、種まきがこのホスト名を登録している。違うと、サインインできない。
    postcondition {
      condition     = self.output.properties.configuration.ingress.fqdn == try(local.seed.portal_hostname, null)
      error_message = "ポータルのホスト名が、config/seed.yaml の portal_hostname と違う。種まき（uv run alzkit seed apply）をやり直して、結果をコミットする。"
    }
  }
}

# サインインしていないリクエストは、アプリに届く前に、Entra ID のサインイン画面へ送る。
# アプリは、ここを通ってきたリクエストだけを、サインイン済みとして扱う（src/alzportal/auth.py の from_sign_in）。
resource "azapi_resource" "auth" {
  type      = "Microsoft.App/containerApps/authConfigs@2026-07-01"
  parent_id = azapi_resource.app.id
  name      = "current"

  body = {
    properties = {
      platform = { enabled = true }
      globalValidation = {
        unauthenticatedClientAction = "RedirectToLoginPage"
        redirectToProvider          = "azureactivedirectory"
      }
      httpSettings = { requireHttps = true }
      identityProviders = {
        azureActiveDirectory = {
          enabled = true
          # シークレットを持たない。サインインの結果は、ID トークンで受け取る。
          registration = {
            clientId     = local.client_id
            openIdIssuer = "https://login.microsoftonline.com/${module.config.tenant_id}/v2.0"
          }
          validation = {
            allowedAudiences = [local.client_id]
            # 受け付けるのは、ポータル自身のサインインと、読み取り専用の CI 用の ID（実環境の画面のテスト）だけ。
            # テナントのほかのアプリが取ったトークンは、受け付けない。
            defaultAuthorizationPolicy = {
              allowedApplications = [local.client_id, local.seed.plan_client_id]
            }
          }
        }
      }
    }
  }
}

# --- 定期通知 -------------------------------------------------------------------
#
# リスクの高い項目を、ポータルの「お知らせ」に出し、設定でオンならメールでも送る（FR-PRT-17）。
# 時刻は設定の頻度で決まる（module.config の notifications.schedule。協定世界時）。
# 使った分だけの課金で、週 1 回、数分の実行は、Container Apps の無料の範囲に収まる。

resource "azapi_resource" "notify" {
  type      = "Microsoft.App/jobs@2026-07-01"
  parent_id = local.portal.resource_group_id
  name      = local.portal.notify_job_name
  location  = module.config.control_plane.location
  tags      = module.config.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [local.portal.identity_id]
  }

  body = {
    properties = {
      environmentId       = local.portal.environment_id
      workloadProfileName = "Consumption"
      configuration = {
        triggerType = "Schedule"
        # メールは 1 時間に 10 通までなので、宛先が多いと時間がかかる（src/alzportal/notices.py の SENDING_BUDGET）。
        replicaTimeout    = 4 * 3600
        replicaRetryLimit = 0
        scheduleTriggerConfig = {
          cronExpression         = local.notifications.schedule
          parallelism            = 1
          replicaCompletionCount = 1
        }
      }
      template = {
        containers = [{
          name      = "notify"
          image     = local.image
          command   = ["python3", "-c", file("${path.module}/start.py"), "notify"]
          env       = local.env
          resources = { cpu = 0.5, memory = "1Gi" }
        }]
      }
    }
  }

  # このスタックの ID へのロールの割り当て（bootstrap スタック）は、効くまでに数分かかることがある。
  retry = {
    error_message_regex = concat(module.config.retry.transport, ["AuthorizationFailed", "LinkedAuthorizationFailed"])
  }
}

# メールの送信元。Azure が管理するドメイン（<…>.azurecomm.net）を使う。独自ドメインの用意は要らない。
# 窓口も送信元も、使った分だけの課金で、置いておくだけなら費用はかからない。

resource "azapi_resource" "email_service" {
  count = local.notifications.email ? 1 : 0

  type      = "Microsoft.Communication/emailServices@2026-03-18"
  parent_id = local.portal.resource_group_id
  name      = local.portal.email_service_name
  location  = "global"
  tags      = module.config.tags

  body = {
    properties = { dataLocation = local.data_location }
  }

  retry = {
    error_message_regex = concat(module.config.retry.transport, module.config.retry.children, ["AuthorizationFailed", "LinkedAuthorizationFailed"])
  }
}

resource "azapi_resource" "email_domain" {
  count = local.notifications.email ? 1 : 0

  type      = "Microsoft.Communication/emailServices/domains@2026-03-18"
  parent_id = azapi_resource.email_service[0].id
  name      = "AzureManagedDomain"
  location  = "global"
  tags      = module.config.tags

  body = {
    properties = {
      domainManagement = "AzureManaged"
      # 開封やリンクのクリックは記録しない。
      userEngagementTracking = "Disabled"
    }
  }

  response_export_values = ["properties.mailFromSenderDomain"]
}

# 送信の窓口。鍵での認証は切り、ポータルのマネージド ID だけで送る（送れるのは、bootstrap が割り当てる
# <root_id>-portal-mail のロールを持つ ID だけ）。
resource "azapi_resource" "communication" {
  count = local.notifications.email ? 1 : 0

  type      = "Microsoft.Communication/communicationServices@2026-03-18"
  parent_id = local.portal.resource_group_id
  name      = local.portal.communication_name
  location  = "global"
  tags      = module.config.tags

  body = {
    properties = {
      dataLocation     = local.data_location
      linkedDomains    = [azapi_resource.email_domain[0].id]
      disableLocalAuth = true
    }
  }

  response_export_values = ["properties.hostName"]
}

# --- エージェントのモデル ---------------------------------------------------------
# 置き場所（Foundry のリソース）とプロジェクトは、種まきが作る。払い出しごとのプロジェクトは、払い出しのスタックが作る。

# コンテンツフィルター。既定（Microsoft.DefaultV2）に、間接的な攻撃（ツールの結果に紛れ込ませた指示）の検出を足す。
# 既定には、それがない。エージェントは、Azure の資源の中身や Microsoft Learn の文書を読むので、要る。
resource "azapi_resource" "content_filter" {
  type      = "Microsoft.CognitiveServices/accounts/raiPolicies@2026-11-01"
  parent_id = local.portal.foundry_id
  name      = "agents"

  body = {
    properties = {
      basePolicyName = "Microsoft.DefaultV2"
      mode           = "Blocking"
      contentFilters = concat(
        flatten([
          for name in ["Hate", "Sexual", "Violence", "Selfharm"] : [
            for source in ["Prompt", "Completion"] : {
              name = name, source = source, severityThreshold = "Medium", blocking = true, enabled = true
            }
          ]
        ]),
        [
          { name = "Jailbreak", source = "Prompt", blocking = true, enabled = true },
          { name = "Indirect Attack", source = "Prompt", blocking = true, enabled = true },
          { name = "Protected Material Text", source = "Completion", blocking = true, enabled = true },
          { name = "Protected Material Code", source = "Completion", blocking = false, enabled = true },
        ],
      )
    }
  }

  retry = {
    error_message_regex = concat(module.config.retry.transport, ["AuthorizationFailed", "LinkedAuthorizationFailed"])
  }
}

# モデル。使った分だけの課金（Global Standard）で、置いておくだけなら費用はかからない。
# 版は固定する。自動で替わるのは、その版が廃止される日だけ。新しい版へは、評価に合格してから PR で替える。
resource "azapi_resource" "model" {
  for_each = { for model in local.agents.models : model.name => model }

  type      = "Microsoft.CognitiveServices/accounts/deployments@2026-11-01"
  parent_id = local.portal.foundry_id
  name      = each.key

  body = {
    sku = { name = "GlobalStandard", capacity = each.value.capacity }
    properties = {
      model                = { format = "OpenAI", name = each.key, version = each.value.version }
      versionUpgradeOption = "OnceCurrentVersionExpired"
      raiPolicyName        = azapi_resource.content_filter.name
    }
  }

  # 同じリソースの配置は、1 つずつしか変えられない（ほかの変更の途中だと、断られる）。
  retry = {
    error_message_regex = concat(module.config.retry.transport, ["AuthorizationFailed", "LinkedAuthorizationFailed", "RequestConflict", "AnotherOperationInProgress"])
  }
}

