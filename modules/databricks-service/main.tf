# Databricks の共有サービス、または、払い出し 1 つに専用の一式（docs/adr/ADR-0055-databricks-service.md）。
#
# - 計算は、サーバーレスだけ。クラスターの仮想マシンを、このサブスクリプションには作らない
# - チームのデータは、このサブスクリプションの、閉じたストレージに置く。暗号化の鍵も、この一式だけのもの
# - 外への通信は、書いた接続先だけに絞る。中へは、ブラウザーと、書いた範囲からの利用者の道具だけを通す
# - チームごとに、データの場所（カタログ）と、SQL の計算を 1 つずつ作る。中に作るものは、チームのもの
#
# Azure の部品はここ、Databricks の中の部品は account.tf と teams.tf にある。

locals {
  # 世界で 1 つの名前に付ける番号。Key Vault は、消しても、しばらく名前が残る（論理的な削除）。
  # Databricks が自動で作るカタログは、ワークスペースの名前になり、ワークスペースを消しても残ることがある。
  # 作った時刻を混ぜて、消した後に作り直しても、同じ名前にならないようにする。
  suffix = substr(sha256("${var.subscription}/${terraform_data.created.input}"), 0, 8)
  names = {
    key_vault = "kv-dbx-${local.suffix}"
    storage   = "stdbx${local.suffix}"
  }

  # サービスタグでの、リージョンの書き方。主リージョンに選べるもの（alzkit.config.VERIFIED_REGIONS）だけを書く。
  service_tag_regions = { japaneast = "JapanEast" }

  storage_blob_data_contributor = "ba92f5b4-2d11-453d-a403-e96b0029c9fe"
  # ロール割り当ての名前（GUID）を決めるための名前空間。変えると、割り当てが作り直しになる。
  assignment_namespace = "8c1d2f4e-5b7a-4e0c-9f36-1a6d3e7b9c52"
}

# 作った時刻。名前の番号に使う。後から変えない。
resource "terraform_data" "created" {
  input = plantimestamp()

  lifecycle {
    ignore_changes = [input]
  }
}

# 仮想ネットワークも、管理用のリソースグループも要らない形（サーバーレス）。後から変えられない。
resource "azapi_resource" "workspace" {
  type      = "Microsoft.Databricks/workspaces@2026-01-01"
  parent_id = var.resource_group_id
  name      = "dbw-${var.name}-${local.suffix}"
  location  = var.location
  tags      = var.tags

  body = {
    sku = { name = "Premium" }
    properties = {
      computeMode         = "Serverless"
      publicNetworkAccess = "Enabled"
    }
  }

  # 自動で作られたカタログも、一緒に消す。使えないようにしてあり、チームのデータは入っていない（teams.tf）。
  delete_query_parameters = { forceDeletion = ["true"] }

  # アカウントの ID は、ここには出ない。パイプラインが、ワークスペースの入口から読む（alzkit.databricks）。
  response_export_values = ["properties.workspaceId", "properties.workspaceUrl"]
  retry                  = { error_message_regex = var.retry_errors }
}

# Databricks が、ストレージを読み書きするときの ID。鍵もパスワードもない。
resource "azapi_resource" "connector" {
  type      = "Microsoft.Databricks/accessConnectors@2026-01-01"
  parent_id = var.resource_group_id
  name      = "dbac-${var.name}"
  location  = var.location
  tags      = var.tags

  identity {
    type = "SystemAssigned"
  }

  response_export_values = ["identity.principalId"]
  retry                  = { error_message_regex = var.retry_errors }
}

module "files" {
  source = "../encrypted-storage"

  subscription         = var.subscription
  resource_group_id    = var.resource_group_id
  tenant_id            = var.tenant_id
  location             = var.location
  tags                 = var.tags
  hierarchical         = true
  assignment_namespace = local.assignment_namespace
  retry_errors         = var.retry_errors
  # 鍵を使うロールが効くまでの、ストレージの断り方。書き方の誤り（KeyVaultPropertiesInvalid）は、待っても直らない。
  retry_key = ["KeyVault($|[^P])", "Key Vault", "unwrapKey", "wrapKey"]

  names = {
    identity  = "id-${var.name}-databricks-encryption"
    key_vault = local.names.key_vault
    storage   = local.names.storage
    perimeter = "nsp-${var.name}-databricks"
  }

  inbound = {
    # データの場所の登録と、権限の確認。Databricks が、上の ID（connector）で読む。
    "from-connector" = { subscriptions = [{ id = var.subscription }] }
    # 計算。チームごとに期限つきで渡される許可（SAS）で読み書きするので、ID では見分けられない。
    # どちらの決まりが欠けても、読み書きできない（2026-12-27、実環境で確認）。
    "from-compute" = { serviceTags = ["AzureDatabricksServerless.${local.service_tag_regions[var.location]}"] }
  }
}

# チームごとに、置く場所を分ける。どのチームが読めるかは、Databricks の側（カタログ）で決まる。
resource "azapi_resource" "container" {
  for_each = var.teams

  type      = "Microsoft.Storage/storageAccounts/blobServices/containers@2026-09-01"
  parent_id = "${module.files.storage_id}/blobServices/default"
  name      = each.key

  body = { properties = { publicAccess = "None" } }

  response_export_values = []
  retry                  = { error_message_regex = var.retry_errors }
}

resource "azapi_resource" "connector_role" {
  type      = "Microsoft.Authorization/roleAssignments@2022-04-01"
  parent_id = module.files.storage_id
  name      = uuidv5(local.assignment_namespace, "${azapi_resource.connector.id}/files")

  body = {
    properties = {
      roleDefinitionId = "${var.subscription}/providers/Microsoft.Authorization/roleDefinitions/${local.storage_blob_data_contributor}"
      principalId      = azapi_resource.connector.output.identity.principalId
      principalType    = "ServicePrincipal"
      description      = "Databricks が、チームのデータを読み書きする。"
    }
  }

  replace_triggers_refs = ["properties.principalId"]
  # 作ったばかりの ID は、Entra ID に反映されるまで少しかかる。
  retry = { error_message_regex = concat(var.retry_errors, ["PrincipalNotFound"]) }
}
