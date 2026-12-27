# チームごとに作るもの: データの場所（カタログ）と、SQL の計算。
#
# 表、ノートブック、ジョブ、ダッシュボードなど、中に作るものはチームのもの。基盤は触らない。

locals {
  # カタログの名前は、同じ地域の Databricks（ほかの一式も含む）で 1 つ。SQL で書きやすいように、下線でつなぐ。
  # 会社で共有する一式ではチームの名前だけ、専用の一式では払い出しの名前を前に付ける。
  catalogs = {
    for team in keys(var.teams) : team => replace("${var.shared ? "" : "${var.name}_"}${team}", "-", "_")
  }

  # ワークスペースと一緒に、Databricks が自動で作るカタログ。
  default_catalog = replace(azapi_resource.workspace.name, "-", "_")
}

resource "databricks_storage_credential" "this" {
  name           = azapi_resource.connector.name
  comment        = "チームのデータを置くストレージを読み書きする ID"
  api            = "workspace"
  isolation_mode = "ISOLATION_MODE_ISOLATED"
  force_destroy  = true

  azure_managed_identity {
    access_connector_id = azapi_resource.connector.id
  }

  provider_config {
    workspace_id = local.workspace_id
  }

  depends_on = [
    azapi_resource.connector_role,
    databricks_mws_permission_assignment.pipeline,
    databricks_workspace_network_option.this,
  ]
}

resource "databricks_external_location" "team" {
  for_each = var.teams

  name            = local.catalogs[each.key]
  url             = "abfss://${azapi_resource.container[each.key].name}@${local.names.storage}.dfs.core.windows.net/"
  credential_name = databricks_storage_credential.this.name
  comment         = "チーム ${each.value.display_name} のデータを置くコンテナー"
  isolation_mode  = "ISOLATION_MODE_ISOLATED"
  # 新しいファイルの通知は、Azure 側に通知の部品と、もっと強い権限が要る。
  enable_file_events = false
  force_destroy      = true

  provider_config {
    workspace_id = local.workspace_id
  }

  depends_on = [module.files]
}

resource "databricks_catalog" "team" {
  for_each = var.teams

  name           = local.catalogs[each.key]
  comment        = "チーム ${each.value.display_name} のデータの場所。基盤が作った。中身は、チームが自由に作る。"
  storage_root   = "${databricks_external_location.team[each.key].url}catalog"
  isolation_mode = "ISOLATED"
  force_destroy  = true

  provider_config {
    workspace_id = local.workspace_id
  }
}

# チームの分だけを決める。チームが、ほかのチームに見せるために足した権限は、そのまま残る。
resource "databricks_grant" "catalog" {
  for_each = var.teams

  catalog    = databricks_catalog.team[each.key].name
  principal  = each.value.group_name
  privileges = ["ALL_PRIVILEGES", "MANAGE"]

  provider_config {
    workspace_id = local.workspace_id
  }

  depends_on = [databricks_account_iam_workspace_assignment_v2.team]
}

# Databricks が自動で作るカタログは、ワークスペースの全員が表を作れて、中身も全員に見える。
# データも、このサブスクリプションの外（Databricks の置き場所）に入る。作れるのを、パイプラインの ID だけにする。
resource "databricks_grants" "default_schema" {
  schema = "${local.default_catalog}.default"

  grant {
    principal  = var.administrator_client_id
    privileges = ["USE_SCHEMA"]
  }

  provider_config {
    workspace_id = local.workspace_id
  }

  depends_on = [databricks_mws_permission_assignment.pipeline, databricks_workspace_network_option.this]
}

# SQL の計算。使うと動き出し、使い終わると止まる。止まっているあいだは、料金がかからない。
# 同時に動く台数を 1 にして、1 時間あたりの料金に上限を付ける。
resource "databricks_sql_endpoint" "team" {
  for_each = var.teams

  name                      = each.key
  cluster_size              = var.sql_size
  max_num_clusters          = 1
  auto_stop_mins            = 5
  warehouse_type            = "PRO"
  enable_serverless_compute = true
  no_wait                   = true

  tags {
    custom_tags {
      key   = "team"
      value = each.key
    }
  }

  provider_config {
    workspace_id = local.workspace_id
  }

  depends_on = [databricks_mws_permission_assignment.pipeline, databricks_workspace_network_option.this]
}

# 使う（止まっていれば動かす）だけ。大きさは、チームには変えられない。
resource "databricks_permissions" "sql" {
  for_each = var.teams

  sql_endpoint_id = databricks_sql_endpoint.team[each.key].id

  access_control {
    group_name       = each.value.group_name
    permission_level = "CAN_USE"
  }

  provider_config {
    workspace_id = local.workspace_id
  }

  depends_on = [databricks_account_iam_workspace_assignment_v2.team]
}
